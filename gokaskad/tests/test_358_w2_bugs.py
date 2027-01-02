"""Wave 2 backend regression tests: lifecycle state consistency, resilience, and security hardening.

Covers:
1. manage.exit_add & manage.exit_del node state/code/detail + active access/ack task reconciliation,
   collector snapshot fast-path, healthy fast-path, reach cleanup, and foreign-input guards.
2. flow._take partial-legs legs_detail + exits parity, flow._setup SSH ControlMaster close,
   flow.show_access transient pre-secret rollback & post-secret ack handoff, flow._drive ack
   leg_down restoration after transient SSH error, access-show atomic timeout, and delete/retry guards.
3. agent.py Backlog P2: docker-user-lock gateway IP migration syncing COMPAT_CONF (ru_v4/ru_v6),
   ip6tables/iptables kaskad-compat rules, WhiteVPN whitevpn_allow ipset & custom.txt, and
   _docker_user_rollback_family created_chain guard.
4. web.py crashed pre-PID transient unit startup lockout recovery, systemctl reset-failed before
   systemd-run, race safety with fast FINAL state, _take_opts addr6="none" parity, and result.py
   foreign-input family/profile validation.
5. panel/nodes.py DELETE /exits/<exit> reconciled node payload, POST /access api._changed() broadcast,
   and _read_body partial-password buffer wiping on stream read error.
"""
# k3-select: files=!* — sandbox node and fake runners in temp directories

import json
import os
import shutil
import stat
import tempfile
import unittest
from unittest import mock

from kaskad import sysrun
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw.nodes import agent, flow, manage, result, store, web
from kaskad.panel import api as papi, nodes as pnodes
from tests import nodes_world as nw
from tests.gw.test_w1w2_gap_a import _StatefulNodeEnv
from tests.panel.test_panel_nodes import NodesWebCase
from tests.test_nodes_agent import AgentCase
from tests.test_nodes_u import UCase, V4B


class ExitAddDelStateReconcileTest(UCase):
    """Bug 1A & 1B: manage.exit_add & manage.exit_del node state and active task reconciliation."""

    def test_exit_add_recovers_leg_down_to_e_legs_some_and_ready(self):
        flow.HOOKS.alive = False
        res, _ui = self.add(families=[4])
        self.w.goinstall()
        n = self.node(res["node"])
        e1 = n["exits"][0]["id"]
        self.assertEqual((n["state"], n["code"]), ("leg_down", "E_LEG_DOWN"))

        # Add a working IPv6 exit while IPv4 stays down -> ready with E_LEGS_SOME (1 of 2 down)
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {i: (i != e1) for i in ids}):
            out = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertTrue(out["legs"])
        n2 = self.node(n["id"])
        self.assertEqual((n2["state"], n2["code"], n2["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))

        # Now IPv4 recovers too; adding a 3rd working exit reconciles to fully ready (code=None)
        self.w.goinstall(extra_addrs=[V4B])
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {i: True for i in ids}):
            out2 = manage.exit_add(n["id"], "goamnezia", V4B)
        self.assertTrue(out2["legs"])
        n3 = self.node(n["id"])
        self.assertEqual((n3["state"], n3["code"], n3["detail"]), ("ready", None, {}))

    def test_exit_add_down_exit_on_ready_node_sets_e_legs_some_and_uses_snapshot(self):
        n, _ui = self.ready()
        e1 = n["exits"][0]["id"]

        # Snapshot already knows e1 is usable -> adding down e2 must NOT probe e1!
        seen_ids = []

        def probe_legs(ids):
            seen_ids.append(list(ids))
            return {i: (i == e1) for i in ids}

        snap = {"exits": {e1: {"state": "ok"}}}
        with mock.patch.object(flow, "health_snapshot", return_value=snap), \
                mock.patch.object(flow.HOOKS, "legs", side_effect=probe_legs):
            out = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)

        self.assertFalse(out["legs"])
        e2 = out["exit"]["id"]
        self.assertTrue(seen_ids)
        self.assertTrue(all(ids == [e2] for ids in seen_ids), seen_ids)
        n2 = self.node(n["id"])
        self.assertEqual((n2["state"], n2["code"], n2["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))

    def test_exit_add_healthy_on_ready_node_fast_path_no_extra_probe(self):
        n, _ui = self.ready()
        e1 = n["exits"][0]["id"]
        seen_ids = []

        def probe_legs(ids):
            seen_ids.append(list(ids))
            return {i: True for i in ids}

        with mock.patch.object(flow.HOOKS, "legs", side_effect=probe_legs):
            out = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)

        self.assertTrue(out["legs"])
        self.assertEqual(seen_ids, [[out["exit"]["id"]]])
        self.assertNotIn(e1, seen_ids[0])
        n2 = self.node(n["id"])
        self.assertEqual((n2["state"], n2["code"], n2["detail"]), ("ready", None, {}))

    def test_exit_del_reconciles_e_legs_some_to_ready_or_leg_down_and_uses_snapshot(self):
        def one_down_one_up(ids):
            return {ids[0]: False, ids[1]: True} if len(ids) == 2 else {i: True for i in ids}

        with mock.patch.object(flow.HOOKS, "legs", side_effect=one_down_one_up):
            res, _ui = self.add(families=[4, 6])
        self.w.goinstall()
        n = self.node(res["node"])
        e_bad, e_good = n["exits"][0], n["exits"][1]
        self.seed(e_bad, e_good)
        self.assertEqual((n["state"], n["code"], n["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))

        # Subcase A: delete broken exit with collector snapshot knowing e_good is ok -> 0 probes, fully ready!
        with mock.patch("kaskad.gw.ops.exit_del"), \
                mock.patch.object(flow, "health_snapshot", return_value={"exits": {e_good["id"]: {"state": "ok"}}}), \
                mock.patch.object(flow.HOOKS, "legs", side_effect=AssertionError("snapshot suffices")):
            manage.exit_del(n["id"], e_bad["name"])

        n_ok = self.node(n["id"])
        self.assertEqual((n_ok["state"], n_ok["code"], n_ok["detail"]), ("ready", None, {}))

        # Subcase B: re-create partial state and delete the GOOD exit -> reconciles to leg_down!
        store.update_node(n["id"], exits=[e_bad, e_good], state="ready", code="E_LEGS_SOME",
                          detail={"down": 1, "total": 2})
        self.seed(e_bad, e_good)
        with mock.patch("kaskad.gw.ops.exit_del"), \
                mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {i: (i == e_good["id"]) for i in ids}):
            manage.exit_del(n["id"], e_good["name"])

        n_down = self.node(n["id"])
        self.assertEqual((n_down["state"], n_down["code"], n_down["detail"]), ("leg_down", "E_LEG_DOWN", {}))

    def test_exit_del_last_dead_exit_clears_leg_down(self):
        flow.HOOKS.alive = False
        res, _ui = self.add(families=[4])
        self.w.goinstall()
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["code"]), ("leg_down", "E_LEG_DOWN"))
        self.seed(n["exits"][0])

        with mock.patch("kaskad.gw.ops.exit_del"):
            manage.exit_del(n["id"], n["exits"][0]["name"])

        n2 = self.node(n["id"])
        self.assertEqual(n2["exits"], [])
        self.assertEqual((n2["state"], n2["code"], n2["detail"]), ("ready", None, {}))

    def test_exit_add_and_del_sync_active_access_task_and_survive_ack(self):
        flow.HOOKS.alive = False
        res = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com", families=[4]), nw.ui(), follow=False)
        t = flow.run(res["iid"], stop="access")
        self.w.goinstall()
        self.assertEqual(t["step"], "access")
        self.assertIs(t["legs_ok"], False)
        n = self.node(res["node"])
        e1 = n["exits"][0]
        self.assertEqual((n["state"], n["code"]), ("leg_down", "E_LEG_DOWN"))

        # Add working IPv6 exit while task is in step="access" -> task legs_ok="some" + legs_detail synced
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {i: (i != e1["id"]) for i in ids}):
            out = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        e2 = out["exit"]
        t2 = store.load_task(res["iid"])
        self.assertEqual((t2["legs_ok"], t2["legs_detail"]), ("some", {"down": 1, "total": 2}))

        # Delete dead IPv4 exit while task is STILL in step="access" -> task legs_ok=True, legs_detail={}
        self.seed(e1)
        with mock.patch("kaskad.gw.ops.exit_del"), \
                mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {i: (i == e2["id"]) for i in ids}):
            manage.exit_del(n["id"], e1["name"])
        t3 = store.load_task(res["iid"])
        self.assertEqual((t3["legs_ok"], t3["legs_detail"]), (True, {}))

        # Completing access -> ack -> done preserves the reconciled ready state!
        store.update_task(res["iid"], access_until=0)
        flow.run(res["iid"])
        n_final = self.node(res["node"])
        self.assertEqual((n_final["state"], n_final["code"], n_final["detail"]), ("ready", None, {}))
        self.assertEqual(store.load_task(res["iid"])["step"], "done")

    def test_reach_cleanup_and_foreign_int_and_bool_port_guards(self):
        n, _ui = self.ready(families=(4, 6))
        store.update_node(n["id"], reach="E_SSH_CONNECT")
        self.seed(*n["exits"])
        # local=True exit_del keeps reach
        with mock.patch("kaskad.gw.ops.exit_del"):
            manage.exit_del(n["id"], n["exits"][1]["name"], local=True)
        self.assertEqual(self.node(n["id"])["reach"], "E_SSH_CONNECT")
        # SSH exit_add clears stale SSH reach
        manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertIsNone(self.node(n["id"])["reach"])

        # Foreign non-int/bool applied_v4/applied_v6/removed must not crash _apply_docker_user
        fake_sess = mock.Mock()
        with mock.patch.object(manage, "_call", return_value={
            "ok": True, "code": "OK", "applied_v4": "evil", "applied_v6": True, "removed": None,
        }):
            out = manage._apply_docker_user(self.node(n["id"]), True, gw_ips=["198.51.100.7"], sess=fake_sess)
        self.assertEqual((out["applied_v4"], out["applied_v6"], out["removed"]), (0, 0, 0))

        # _run_heal_compat rejects bool values in extra_udp/extra_tcp
        sent = {}

        def capture_call(_sess, action, _words, stdin):
            sent[action] = json.loads(stdin.decode("ascii"))
            return {"ok": True, "code": "OK", "fixed": [], "all_healed": True}

        with mock.patch.object(manage, "_call", side_effect=capture_call):
            manage._run_heal_compat(self.node(n["id"]), fake_sess, gw_ips=["198.51.100.7"],
                                    extra_udp=[True, 51820], extra_tcp=[False, 8443])
        self.assertNotIn(1, sent["heal-compat"]["udp_ports"])
        self.assertIn(51820, sent["heal-compat"]["udp_ports"])
        self.assertIn(8443, sent["heal-compat"]["tcp_ports"])


class TakeLegsDetailAndLifecycleTest(UCase):
    """Bug 2 + deep audit fixes in flow.py."""

    def test_take_persists_legs_detail_and_exits_parity(self):
        self.w.goinstall()
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {ids[0]: False, ids[1]: True}):
            res, _ui = self.add(families=[4, 6], take=True)
        t = store.load_task(res["iid"])
        n = self.node(res["node"])
        self.assertEqual((t["step"], t["legs_ok"], t["legs_detail"]), ("done", "some", {"down": 1, "total": 2}))
        self.assertEqual(t["exits"], n["exits"])

        # All-up take clears legs_detail to {}
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(res["node"])
        self.w.fire_timers()
        self.w.goinstall()
        res2, _ui2 = self.add(families=[4, 6], take=True)
        t2 = store.load_task(res2["iid"])
        self.assertEqual((t2["step"], t2["legs_ok"], t2["legs_detail"]), ("done", True, {}))

    def test_setup_closes_kaskad_session_on_success_and_failure(self):
        closed = []
        orig_ks = flow.kaskad_session

        def spy_ks(node, iid=None):
            s = orig_ks(node, iid)
            orig_close = s.close

            def wrap_close():
                closed.append(True)
                return orig_close()
            s.close = wrap_close
            return s

        with mock.patch.object(flow, "kaskad_session", side_effect=spy_ks):
            res, _ui = self.add(families=[4])
        self.assertGreaterEqual(len(closed), 2)  # _setup + run both closed their sessions

        # Also verify _setup closes ks when version check raises
        closed.clear()
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(res["node"])
        self.w.fire_timers()
        self.w.set_plan({"version": {"before": 99}})
        with mock.patch.object(flow, "kaskad_session", side_effect=spy_ks):
            with self.assertRaises(flow.NodeError) as cm:
                self.add(families=[4])
        self.assertEqual(cm.exception.ncode, "E_SETUP_FAILED")
        self.assertEqual(len(closed), 1)

    def test_show_access_transient_ssh_recovery_and_once_only_guarantee(self):
        res = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com", families=[4]), nw.ui(), follow=False)
        t = flow.run(res["iid"], stop="access")
        self.assertEqual(t["step"], "access")

        # 1. Transient SSH failure BEFORE secrets shown -> step reverts to "access" (not stuck in "access-show"!)
        self.w.set_plan({"install-result": {"before": 99}})
        ui_fail = nw.ui()
        with self.assertRaises(flow.sshc.SshError):
            flow.show_access(res["iid"], ui_fail)
        self.assertEqual(ui_fail.shown, [])
        self.assertEqual(store.load_task(res["iid"])["step"], "access")

        # 2. Transient SSH failure AFTER secrets shown (during install-ack) -> step moves to "ack" + access_shown=True
        #    so secrets are NEVER shown twice and service/retry finishes ack without access_lost=True!
        self.w.set_plan({"install-ack": {"before": 99}})
        ui_ok = nw.ui()
        with self.assertRaises(flow.sshc.SshError):
            flow.show_access(res["iid"], ui_ok)
        self.assertTrue(any("Pw-fake" in x for x in ui_ok.shown))
        t_after = store.load_task(res["iid"])
        self.assertEqual(t_after["step"], "ack")
        self.assertTrue(t_after.get("access_shown"))
        self.assertFalse(t_after.get("access_lost"))
        # Calling show_access a second time refuses (once-only guarantee!)
        self.assertFalse(flow.show_access(res["iid"], nw.ui()))

        # Recover SSH and finish ack -> done cleanly
        self.w.set_plan({})
        flow.run(res["iid"])
        self.assertEqual(store.load_task(res["iid"])["step"], "done")
        self.assertEqual(self.node(res["node"])["state"], "ready")

    def test_show_access_missing_node_returns_false_cleanly(self):
        res = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com", families=[4]), nw.ui(), follow=False)
        flow.run(res["iid"], stop="access")
        store.drop_node(res["node"])
        self.assertFalse(flow.show_access(res["iid"], nw.ui()))
        self.assertEqual(store.load_task(res["iid"])["step"], "access")

    def test_ack_retry_restores_leg_down_when_legs_ok_is_false(self):
        flow.HOOKS.alive = False
        self.w.set_plan({"install-ack": {"before": 99}})
        res, _ui = self.add(families=[4])
        n_halted = self.node(res["node"])
        self.assertEqual((n_halted["state"], n_halted["code"]), ("check_again", "E_SSH_CONNECT"))

        self.w.set_plan({})
        flow.retry(res["node"])
        n_done = self.node(res["node"])
        self.assertEqual((n_done["state"], n_done["code"], n_done["detail"]), ("leg_down", "E_LEG_DOWN", {}))
        self.assertEqual(store.load_task(res["iid"])["step"], "done")

    def test_access_show_timeout_does_not_clobber_done_and_retry_rejects_deleting(self):
        res = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com", families=[4]), nw.ui(), follow=False)
        flow.run(res["iid"], stop="access")
        # Simulate concurrent completion to "done" while _drive saw "access-show" at loop top
        store.update_task(res["iid"], step="access-show", access_until=0)
        orig_load = store.load_task
        calls = [0]

        def racing_load(iid):
            calls[0] += 1
            if calls[0] == 1:
                return orig_load(iid)  # loop top sees access-show
            # Before locked transition, show_access completed the task!
            if calls[0] == 2:
                store.update_task(iid, step="done", access_shown=True)
            return orig_load(iid)

        with mock.patch.object(store, "load_task", side_effect=racing_load):
            t_end = flow.run(res["iid"])
        self.assertEqual(t_end["step"], "done")
        self.assertFalse(t_end.get("access_lost"))

        # flow.retry refuses a node currently being deleted
        store.update_node(res["node"], deleting={"pid": os.getpid(), "at": int(flow._now())})
        with self.assertRaises(ConflictError):
            flow.retry(res["node"])


class AgentCompatIpSyncTest(AgentCase):
    """Bug 3 (Backlog P2): docker-user-lock syncs migrated gateway IPs into COMPAT_CONF & compat rules."""

    def test_docker_user_lock_syncs_gateway_ip_migration_into_compat_conf_and_rules(self):
        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        os.makedirs(self.R + "/opt/block-traffic/whitelist", exist_ok=True)
        os.makedirs(self.R + "/run/systemd/system", exist_ok=True)
        ipset_calls = []

        def mig_run(argv, stdin=None, timeout=60):
            cmd = argv[0]
            if argv[:2] in (["iptables-restore", "--noflush"], ["ip6tables-restore", "--noflush"]):
                fam = "iptables" if cmd == "iptables-restore" else "ip6tables"
                env.tables[fam][agent.DOCKER_LOCK_CHAIN] = ["-N " + agent.DOCKER_LOCK_CHAIN]
                for ln in (stdin or b"").decode("ascii", "replace").splitlines():
                    if ln.startswith("-A " + agent.DOCKER_LOCK_CHAIN):
                        env.tables[fam][agent.DOCKER_LOCK_CHAIN].append(ln)
                return 0, "", ""
            if cmd in ("iptables", "ip6tables") and len(argv) >= 3 and argv[1] in ("-F", "-X"):
                chain = argv[2]
                if chain not in env.tables[cmd]:
                    return 1, "", "No chain"
                if argv[1] == "-F":
                    env.tables[cmd][chain] = ["-N " + chain]
                    return 0, "", ""
                del env.tables[cmd][chain]
                return 0, "", ""
            if cmd == "ipset":
                ipset_calls.append(list(argv))
                if argv[1:3] == ["list", "whitevpn_allow"]:
                    return 0, "Name: whitevpn_allow\n", ""
                if argv[1] in ("add", "del"):
                    return 0, "", ""
                if argv[1] == "save":
                    return 0, "create whitevpn_allow hash:net\n", ""
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=mig_run):
            # Initial heal-compat with old RU gateway IPs
            h0 = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": ["2001:db8:10::1"],
                "udp_ports": [443], "tcp_ports": [443], "need_v6": True, "ssh_port": 22,
                "ufw_enable": True, "domain_tls": False,
            }).encode("ascii"))
            self.assertTrue(h0["ok"], h0)

            # Gateway migrates to NEW IPv4 + IPv6 via docker-user-lock (sync_docker_user / sync_all_docker_user)
            r_mig = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.99"], "allow_v6": ["2001:db8:99::1"],
            }).encode("ascii"))
            self.assertTrue(r_mig["ok"], r_mig)

            # 1. COMPAT_CONF on disk updated atomically (0600) with NEW gateway IPs
            conf_path = self.R + agent.COMPAT_CONF
            self.assertEqual(stat.S_IMODE(os.stat(conf_path).st_mode), 0o600)
            with open(conf_path, encoding="ascii") as f:
                saved = json.load(f)
            self.assertEqual(saved["ru_v4"], ["203.0.113.99"])
            self.assertEqual(saved["ru_v6"], ["2001:db8:99::1"])

            # 2. ip6tables INPUT / OUTPUT / FORWARD / DOCKER-USER kaskad-compat rules use NEW IPv6 (NOT old!)
            in6 = env.tables["ip6tables"]["INPUT"]
            self.assertTrue(any("-s 2001:db8:99::1" in ln for ln in in6), in6)
            self.assertFalse(any("2001:db8:10::1" in ln for ln in in6), in6)
            in4 = env.tables["iptables"]["INPUT"]
            self.assertTrue(any("-s 203.0.113.99" in ln for ln in in4), in4)
            self.assertFalse(any("203.0.113.10" in ln for ln in in4), in4)

            # 3. WhiteVPN whitevpn_allow pruned old IPv4 and persisted new IPv4
            self.assertIn(["ipset", "del", "whitevpn_allow", "203.0.113.10", "-exist"], ipset_calls)
            self.assertIn(["ipset", "add", "whitevpn_allow", "203.0.113.99", "-exist"], ipset_calls)
            with open(self.R + agent.WHITEVPN_WHITELIST_CUSTOM, encoding="utf-8") as f:
                wl = f.read()
            self.assertIn("203.0.113.99 # kaskad-compat", wl)
            self.assertNotIn("203.0.113.10", wl)

            # 4. Boot/timer compat-restore preserves the migrated IPs
            r_rest = self.call("compat-restore", ssh=False, env={})
            self.assertTrue(r_rest["ok"], r_rest)
            self.assertTrue(any("-s 2001:db8:99::1" in ln for ln in env.tables["ip6tables"]["INPUT"]))
            self.assertFalse(any("2001:db8:10::1" in ln for ln in env.tables["ip6tables"]["INPUT"]))

            # 5. Migrating from IPv4+IPv6 to IPv6-only clears decommissioned IPv4 from custom.txt and /etc/ipset.rules
            saves_before = sum(1 for c in ipset_calls if c[:2] == ["ipset", "save"])
            r_v6only = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": [], "allow_v6": ["2001:db8:99::1"],
            }).encode("ascii"))
            self.assertTrue(r_v6only["ok"], r_v6only)
            self.assertIn(["ipset", "del", "whitevpn_allow", "203.0.113.99", "-exist"], ipset_calls)
            self.assertGreater(sum(1 for c in ipset_calls if c[:2] == ["ipset", "save"]), saves_before)
            with open(self.R + agent.WHITEVPN_WHITELIST_CUSTOM, encoding="utf-8") as f:
                self.assertNotIn("203.0.113.99", f.read())
            with open(conf_path, encoding="ascii") as f:
                saved_v6only = json.load(f)
            self.assertEqual(saved_v6only["ru_v4"], [])
            self.assertEqual(saved_v6only["ru_v6"], ["2001:db8:99::1"])

            # 6. Restore dual-stack, then disabling docker-user-lock keeps COMPAT_CONF gateway IPs intact
            self.assertTrue(self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.99"], "allow_v6": ["2001:db8:99::1"],
            }).encode("ascii"))["ok"])
            r_off = self.call("docker-user-lock", json.dumps({"contract": 1, "enabled": False}).encode("ascii"))
            self.assertTrue(r_off["ok"], r_off)
            with open(conf_path, encoding="ascii") as f:
                saved_after_off = json.load(f)
            self.assertEqual(saved_after_off["ru_v4"], ["203.0.113.99"])
            self.assertEqual(saved_after_off["ru_v6"], ["2001:db8:99::1"])

    def test_docker_user_rollback_skips_drop_when_v4_never_created_chain(self):
        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        dropped_v4 = []

        def v6_fail_run(argv, stdin=None, timeout=60):
            if argv[:2] == ["ip6tables-restore", "--noflush"]:
                return 1, "", "ip6tables-restore failed"
            if argv[:3] == ["iptables", "-X", agent.DOCKER_LOCK_CHAIN]:
                dropped_v4.append(argv)
                return 1, "", "No chain/target/match by that name"
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=v6_fail_run):
            r = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": [], "allow_v6": ["2001:db8::1"],
            }).encode("ascii"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "E_IPTABLES_FAILED")
        self.assertEqual(r["detail"]["rollback_ok"], True)
        self.assertEqual(dropped_v4, [])


class WebSessionStartupResilienceTest(unittest.TestCase):
    """Bug 4: crashed pre-PID transient unit lockout, reset-failed, _take_opts addr6=none, result.py guards."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-358-w2-web-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.tmp})
        self._env.start()
        self.addCleanup(self._env.stop)
        self.now = [1_700_000_000.0]
        p = mock.patch.object(web, "_now", lambda: self.now[0])
        p.start()
        self.addCleanup(p.stop)

    def _runner(self, show_out="ActiveState=activating\nLoadState=loaded\n", show_ok=True,
                reset_ok=False, sd_ok=True):
        calls = []

        class _R(object):
            def run(self, argv, timeout=60):
                calls.append(list(argv))
                if argv[:2] == ["systemctl", "reset-failed"]:
                    return sysrun.Result(argv, 0 if reset_ok else 1, "", "")
                if argv[:2] == ["systemctl", "show"]:
                    return sysrun.Result(argv, 0 if show_ok else 1, show_out, "")
                if argv and argv[0] == "systemd-run":
                    return sysrun.Result(argv, 0 if sd_ok else 1, "", "" if sd_ok else "failed")
                return sysrun.Result(argv, 0, "", "")

        return _R(), calls

    def test_launch_resets_failed_unit_before_systemd_run(self):
        runner, calls = self._runner(reset_ok=False, sd_ok=True)
        web._launch(runner, "en")
        self.assertEqual(calls[0], ["systemctl", "reset-failed", web.UNIT + ".service"])
        self.assertEqual(calls[1][0], "systemd-run")
        self.assertIn("--unit=" + web.UNIT, calls[1])

    def test_crashed_pre_pid_unit_immediately_marks_lost_and_allows_retry(self):
        # 1. Start session with real _launch -> writes unit marker on disk, never leaks it in public()
        r_start, _ = self._runner(show_out="ActiveState=activating\nLoadState=loaded\n")
        sid = web.start(r_start, "192.0.2.10", 22, "password", "en")
        raw = web._read()
        self.assertEqual(raw.get("unit"), web.UNIT + ".service")
        self.assertNotIn("unit", web.public(raw))

        # 2. While unit is activating, session is alive and second start raises Busy
        self.assertEqual(web.read(runner=r_start)["step"], "starting")
        with self.assertRaises(web.Busy):
            web.start(r_start, "192.0.2.11", 22, "password", "en")

        # 3. Unit crashes before writing pid (ActiveState=failed or inactive/not-found) -> immediate lost at t+1s!
        self.now[0] += 1.0
        for dead_out in ("ActiveState=failed\nLoadState=loaded\n", "ActiveState=inactive\nLoadState=not-found\n"):
            r_dead, calls = self._runner(show_out=dead_out)
            st = web.read(runner=r_dead)
            self.assertEqual(st["step"], "lost", dead_out)
            self.assertFalse(st["waiting"])
            self.assertIsNone(web.active(runner=r_dead))
            self.assertTrue(any(c[:2] == ["systemctl", "show"] for c in calls))

        # 4. Retry succeeds immediately without waiting START_GRACE=60s!
        r_retry, retry_calls = self._runner(show_out="ActiveState=failed\nLoadState=loaded\n", sd_ok=True)
        sid2 = web.start(r_retry, "192.0.2.11", 22, "password", "en")
        self.assertNotEqual(sid2, sid)
        self.assertIn(["systemctl", "reset-failed", web.UNIT + ".service"], retry_calls)

    def test_pre_pid_race_does_not_overwrite_fast_final_state_and_fallback_on_error(self):
        r_start, _ = self._runner()
        web.start(r_start, "192.0.2.10", 22, "password", "en")
        raw = web._read()

        # Simulate session_main writing step="refused" and exiting right before systemctl show returns inactive
        class _RacingRunner(object):
            def run(self, argv, timeout=60):
                if argv[:2] == ["systemctl", "show"]:
                    web._write(dict(raw, pid=os.getpid(), step="refused", code="E_NODE_PRESENT"))
                    return sysrun.Result(argv, 0, "ActiveState=inactive\nLoadState=not-found\n", "")
                return sysrun.Result(argv, 0, "", "")

        st = web.read(runner=_RacingRunner())
        self.assertEqual(st["step"], "refused")
        self.assertEqual(st["code"], "E_NODE_PRESENT")

        # When systemctl show fails (ok=False), gracefully fall back to START_GRACE
        web._write(raw)
        r_err, _ = self._runner(show_ok=False)
        self.assertEqual(web.read(runner=r_err)["step"], "starting")
        self.now[0] += web.START_GRACE + 1
        self.assertEqual(web.read(runner=r_err)["step"], "lost")

    def test_take_opts_handles_addr6_none_parity(self):
        facts = {
            "v4": ["192.0.2.10"],
            "v6": ["2001:db8:10::2"],
            "products": {"goinstaller": "1.3.2", "goamnezia": "1.0.14", "govless": None},
        }
        o1 = web.what_opts({"take": True, "addr6": "none"}, facts)
        self.assertEqual(o1["families"], [4])
        o2 = web.what_opts({"take": True, "addr6": "none", "families": [4, 6]}, facts)
        self.assertEqual(o2["families"], [4])
        with self.assertRaises(KaskadError):
            web.what_opts({"take": True, "addr6": "none", "families": [6]}, facts)

    def test_result_foreign_input_family_and_profile_guards(self):
        c = result.caps({
            "ok": True,
            "goinstaller": "1.3.2",
            "addrs": [
                {"family": 99, "addr": "2001:db8::1"},
                {"family": 4, "addr": "192.0.2.10"},
                {"family": 6, "addr": "2001:db8::2"},
            ],
            "products": {},
        })
        self.assertEqual(c["addrs"], [
            {"family": 4, "addr": "192.0.2.10"},
            {"family": 6, "addr": "2001:db8::2"},
        ])

        inf = result.info({
            "ok": True,
            "time": 1700000000,
            "node": {"os": "ubuntu-24.04", "arch": "amd64", "mem_mb": 2048, "disk_free_mb": 10000},
            "addrs": [
                {"if": "eth0", "family": 4.0, "addr": "192.0.2.10"},
                {"if": "eth0", "family": 4, "addr": "192.0.2.11"},
            ],
        })
        self.assertEqual([a["addr"] for a in inf["addrs"]], ["192.0.2.11"])

        # Mismatched profile in uadd is rejected
        u = [{"name": "k-0123abcd-awg3-v4", "family": 4, "addr": "192.0.2.10", "profile": "awg3"}]
        bad = {
            "ok": True, "code": "OK", "detail": {},
            "exits": [{
                "name": "k-0123abcd-awg3-v4", "kind": "awg", "profile": "awg2", "line": "2.0",
                "family": 4, "host": "192.0.2.10", "port": 443, "transport": "udp", "format": "conf",
                "key": "[Interface]\n[Peer]\n", "addr": "192.0.2.10", "existed": False,
            }],
        }
        self.assertIsNone(result.uadd(bad, u))


class PanelNodeExitAndSecretHygieneTest(NodesWebCase):
    """Panel API routes: reconciled DELETE /exits/<exit>, POST /access broadcast, _read_body zeroing."""

    def test_panel_exit_del_returns_reconciled_node_and_access_notifies_changed(self):
        sid = self.start()
        self.to_what(sid)
        self.answer(sid, "what", {
            "products": ["goamnezia"], "ga_mode": "lite_site", "domain": "vpn.example.com",
            "families": [4, 6], "accept_terms": True,
        })
        st = self.wait_step(sid, "started")
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {ids[0]: False, ids[1]: True}):
            flow.run(st["iid"], stop="access")
        self.nw.goinstall()

        n = self.nodes()["nodes"][0]
        self.assertEqual((n["state"], n["code"]), ("ready", "E_LEGS_SOME"))
        e_bad, e_good = n["exits"][0], n["exits"][1]

        # POST /access notifies api._changed()
        with mock.patch.object(papi, "_changed", wraps=papi._changed) as changed:
            r_acc = self.call("POST", "/api/gw/nodes/%s/access" % n["id"], {})
        self.assertEqual(r_acc.status, 200, r_acc)
        self.assertTrue(r_acc.json()["shown"])
        self.assertGreaterEqual(changed.call_count, 1)

        # DELETE broken exit returns reconciled node with state="ready", code=None
        with mock.patch("kaskad.gw.ops.exit_del"), \
                mock.patch.object(flow.HOOKS, "legs", side_effect=lambda ids: {i: (i == e_good["id"]) for i in ids}):
            r_del = self.call("DELETE", "/api/gw/nodes/%s/exits/%s?local=1" % (n["id"], e_bad["id"]))
        self.assertEqual(r_del.status, 200, r_del)
        doc = r_del.json()
        self.assertIsNotNone(doc["node"])
        self.assertEqual((doc["node"]["state"], doc["node"]["code"]), ("ready", None))

    def test_panel_access_post_secret_ack_failure_delivers_once_and_pre_secret_reverts(self):
        sid = self.start()
        self.to_what(sid)
        self.answer(sid, "what", {
            "products": ["goamnezia"], "ga_mode": "lite_site", "domain": "vpn.example.com",
            "families": [4], "accept_terms": True,
        })
        st = self.wait_step(sid, "started")
        flow.run(st["iid"], stop="access")
        nid = st["node"]

        # 1. Pre-secret install-result SSH failure -> 409 and task reverts to "access"
        self.nw.set_plan({"install-result": {"before": 99}})
        r0 = self.call("POST", "/api/gw/nodes/%s/access" % nid, {})
        self.assertEqual(r0.status, 409, r0)
        self.assertEqual(r0.json()["code"], "E_SSH_CONNECT")
        self.assertEqual(store.load_task(st["iid"])["step"], "access")

        # 2. Post-secret install-ack SSH failure -> 200 with one-time non-3X-UI lines delivered, task at "ack"
        self.nw.set_plan({"install-ack": {"before": 99}})
        r1 = self.call("POST", "/api/gw/nodes/%s/access" % nid, {})
        self.assertEqual(r1.status, 200, r1)
        self.assertEqual(r1.headers.get("cache-control"), "no-store")
        doc1 = r1.json()
        self.assertTrue(doc1["shown"])
        self.assertTrue(any("Pw-fake" in x for x in doc1["lines"]), doc1)
        t_mid = store.load_task(st["iid"])
        self.assertEqual(t_mid["step"], "ack")
        self.assertTrue(t_mid.get("access_shown"))
        self.assertFalse(t_mid.get("access_lost"))

        # 3. Second call refuses to re-show one-time non-3X-UI secrets
        self.nw.set_plan({})
        r2 = self.call("POST", "/api/gw/nodes/%s/access" % nid, {})
        self.assertEqual(r2.status, 200, r2)
        doc2 = r2.json()
        self.assertFalse(doc2["shown"])
        self.assertEqual(doc2["lines"], [])

    def test_read_body_wipes_partial_password_buffer_on_stream_error(self):
        captured = []

        class _FailStream(object):
            def __init__(self):
                self.n = 0

            def readinto1(self, mv, timeout):
                self.n += 1
                if self.n == 1:
                    secret = b"sid\nMySecretPass"
                    mv[:len(secret)] = secret
                    captured.append(mv.obj)
                    return len(secret)
                raise OSError("connection reset")

        req = mock.Mock(length=64, rfile=_FailStream())
        with self.assertRaises(OSError):
            pnodes._read_body(req)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0], bytearray(pnodes.PW_BODY_MAX))


if __name__ == "__main__":
    unittest.main()
