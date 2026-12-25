"""The whole «add an exit node» offline, the breaks (SPEC-exit-node-install-key §7.4 п. 5–7, 3.5): drops of the
connection, the service killed mid-way, refusals at Ш4 and Ш8 leave nothing of the gateway on the node, the window of
the tag, no files of nodes until a node is added. The world — tests/test_nodes_flow.py (FlowCase)."""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import json
import os
import unittest
from unittest import mock

from kaskad import i18n, paths
from kaskad.errors import KaskadError, USAGE
from kaskad.i18n import tr
from kaskad.gw.nodes import flow, store
from tests import nodes_world as nw
from tests.test_nodes_flow import FlowCase


class Drops(FlowCase):
    """п. 5: the connection breaks."""

    def test_30_failures_on_transfer_and_wait(self):
        self.w.set_plan({"pkg-put": {"before": 30}, "install-status": {"before": 30}, "pkg-begin": {"before": 3}})
        res, ui = self.add()
        self.assertEqual(store.load_task(res["iid"])["step"], "done")
        self.assertEqual(self.node(res["node"])["state"], "ready")
        with open(self.w.plan) as f:
            left = json.load(f)
        self.assertEqual((left["pkg-put"]["before"], left["install-status"]["before"]), (0, 0))
        self.assertEqual(len(self.w.systemd_runs()), 1)

    def test_answers_lost_after_the_action(self):
        self.w.set_plan({"pkg-put": {"after": 5}, "install-start": {"after": 2}, "install-result": {"after": 1},
                         "install-ack": {"after": 1}})
        res, ui = self.add()
        self.assertEqual(store.load_task(res["iid"])["step"], "done")
        self.assertEqual(len(self.w.systemd_runs()), 1)                # the drop after install-start: no 2nd run
        self.assertEqual(len(self.w.hooks.added), 1)

    def test_service_restarted_mid_way(self):
        """The task resumes from its step after a restart of the gateway (7.2 п. 6): the service killed in the middle
        of the transfer and again while waiting — run() goes on from the step of the file; one run on the node."""
        res = flow.add(nw.opts(), nw.ui(), follow=False)
        self.assertEqual(store.load_task(res["iid"])["step"], "transfer")
        real_call, real_wait = flow.agent_call, flow.wait
        puts = []

        def dying_call(sess, action, *a, **kw):
            if action == "pkg-put":
                puts.append(1)
                if len(puts) == 2:
                    raise SystemExit("the gateway restarts")
            return real_call(sess, action, *a, **kw)

        def dying_wait(sess, task):
            raise SystemExit("the gateway restarts")

        with mock.patch.object(flow, "agent_call", dying_call), mock.patch.object(flow, "wait", dying_wait):
            with self.assertRaises(SystemExit):
                flow.run(res["iid"])
            self.assertEqual(store.load_task(res["iid"])["step"], "transfer")
            with self.assertRaises(SystemExit):
                flow.run(res["iid"])
            self.assertEqual(store.load_task(res["iid"])["step"], "wait")
        flow.run(res["iid"])
        self.assertEqual(store.load_task(res["iid"])["step"], "done")
        self.assertEqual(len(self.w.systemd_runs()), 1)
        self.assertEqual(self.node(res["node"])["state"], "ready")

    def test_unreachable_while_waiting(self):
        """The node stays silent past the limits of Ш9: the cleaning comes next (it works: the rollback, unenroll)."""
        self.w.set_plan({"install-status": {"before": 10 ** 6}})
        with mock.patch.object(flow, "CALL_FAILS_MAX", 3):
            res, ui = self.add()
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["code"]), ("failed", "E_SSH_CONNECT"))
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])


    def test_setup_answer_lost_undone(self):
        """The setup ran on the node but its answer never came (every try): the gateway gives up — and undoes it while
        root is still open (the mark ``setup_sent`` is set before the setup goes)."""
        self.w.set_plan({"bash": {"skip": 2, "after": 4}})              # the probe and the check pass, the setup's lost
        with self.assertRaises(flow.NodeError) as c:
            self.add()
        self.assertEqual(c.exception.ncode, "E_SSH_CONNECT")
        self.assertEqual(self.w.leftovers(), [])


class Refusals(FlowCase):
    """п. 6: nothing of the gateway left on the node."""

    def gateway_clean(self, res_iid):
        self.assertIsNone(store.load_task(res_iid))
        self.assertFalse(os.path.exists(store.pkg_dir(res_iid)))

    def test_refusal_at_check(self):
        self.w.set_scenario(check="E_PORT_BUSY", detail={"product": "goamnezia", "proto": "udp", "port": 443,
                                                         "holder": "openvpn"})
        with self.assertRaises(flow.NodeError) as cm:
            self.add()
        self.assertEqual(cm.exception.ncode, "E_PORT_BUSY")
        self.assertEqual(self.w.leftovers(), [])
        self.assertFalse(os.path.exists(self.w.R + "/opt/go-installer"))
        n = store.load()["nodes"][0]
        self.assertEqual((n["state"], n["code"]), ("refused", "E_PORT_BUSY"))
        self.assertIn("openvpn", flow.state_text(n))
        self.gateway_clean(n["iid"])
        self.assertFalse(os.path.exists(store.key_file(n["id"])))

    def test_refusal_at_check_with_root_key(self):
        """The root line «kaskad-setup» the person put goes with the refusal too."""

        class KeyUi(type(nw.ui())):
            def show_secret(ui, lines):
                ui.shown.extend(lines)
                if " kaskad-setup:" in lines[0]:                     # the person puts the line on the node
                    with open(self.w.R + "/root/.ssh/authorized_keys", "a") as f:
                        f.write("ssh-ed25519 AAAAmine me@laptop\n" + lines[0] + "\n")

        self.w.set_scenario(check="E_MEM_LOW", detail={"mem_mb": 1700, "min_mb": 1800})
        ui = KeyUi()
        with self.assertRaises(flow.NodeError):
            flow.add(nw.opts(auth="key"), ui)
        self.assertEqual(self.w.leftovers(), [])
        with open(self.w.R + "/root/.ssh/authorized_keys") as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAAmine me@laptop\n")

    def test_refusals_before_the_check(self):
        busy = "tcp LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:((\"nginx\",pid=1,fd=3))\n"
        for facts, kw, code in (({"mem_kb": 976 * 1024}, {}, "E_MEM_LOW"),
                                ({"os_id": "ubuntu", "ver": "20.04"}, {}, "E_OS_UNSUPPORTED"),
                                ({"ss": busy}, {"ga_mode": "lite_site", "domain": "vpn.example.com"}, "E_PORT_BUSY")):
            self.w.facts(**facts)
            with self.assertRaises(flow.NodeError, msg=code) as cm:
                self.add(**kw)
            self.assertEqual(cm.exception.ncode, code)
            self.assertEqual(self.w.leftovers(), [], code)
            store.save({"schema": 1, "nodes": []})
            self.w.facts()

    def test_busy_udp_443_takes_another_port(self):
        """Лайт: UDP 443 busy on the node — the profile takes a free port (no refusal, nothing moved on the node)."""
        self.w.facts(ss="udp UNCONN 0 0 0.0.0.0:443 0.0.0.0:* users:((\"openvpn\",pid=1,fd=3))\n")
        res, ui = self.add()
        self.assertEqual(self.node(res["node"])["state"], "ready")
        conf = self.w.hooks.added[0][0]
        self.assertNotIn(":443\n", conf)

    def test_mem_low_text(self):
        self.w.facts(mem_kb=976 * 1024)
        with self.assertRaises(flow.NodeError):
            self.add()
        n = store.load()["nodes"][0]
        self.assertIn("2", flow.state_text(n))

    def test_docker_failure_after_rollback(self):
        from kaskad.panel import nodes as panel_nodes
        self.w.set_scenario(apply="failed:docker:overlap")
        res, _ = self.add(port=2288)
        n = self.node(res["node"])
        row = panel_nodes._row(n)
        self.assertEqual(row["code"], "E_INSTALL_FAILED")
        self.assertEqual(row["diagnostic"], "E_DOCKER_OVERLAP")
        self.assertEqual((row["ring"]["stage"], row["ring"]["error"]), (3, True))
        self.assertTrue(row["restart"])
        self.assertIn("amnezia-dns-net", row["text"])
        self.assertIn("iid=" + res["iid"], row["support"])
        self.assertNotIn(n["host"], row["support"])
        self.assertNotIn("PRIVATE", panel_nodes._row(dict(n, message="PRIVATE"))["support"])
        with open(paths.log()) as f:
            self.assertIn("diagnostic=E_DOCKER_OVERLAP", f.read())
        for changed in (dict(state="stuck"), dict(enrolled=True), dict(bound=True)):
            self.assertFalse(panel_nodes._row(dict(n, **changed)).get("restart"))

    def test_legacy_docker_failure(self):
        from kaskad.panel import nodes as panel_nodes
        original = flow.agent_call

        def with_reason(sess, action, *args, **kwargs):
            doc = original(sess, action, *args, **kwargs)
            if action == "install-result":
                doc["docker_failure"] = "service"
            return doc

        self.w.set_scenario(apply="failed:docker")
        with mock.patch.object(flow, "agent_call", with_reason):
            res, _ = self.add()
        n = self.node(res["node"])
        self.assertEqual(panel_nodes._row(n)["diagnostic"], "E_DOCKER_SERVICE")
        self.assertEqual(n["detail"]["step"], "docker:service")
        for step in ("docker", "docker:PRIVATE"):
            detail = {"product": "goamnezia", "step": step}
            self.assertEqual(flow.docker_code(n["code"], detail), "E_DOCKER")
            self.assertNotIn("PRIVATE", flow.text(n["code"], detail, "PRIVATE"))
        self.assertIsNone(flow.docker_code(n["code"], {"product": "govless", "step": "docker"}))

    def test_refusal_at_apply(self):
        for scenario, code in (("failed:product:goamnezia", "E_INSTALL_FAILED"),
                               ("refused:E_DNS_NO_RECORD", "E_DNS_NO_RECORD"), ("die", "E_INSTALL_DEAD")):
            self.w.set_scenario(apply=scenario)
            res, ui = self.add()
            t = store.load_task(res["iid"])
            n = self.node(res["node"])
            self.assertEqual((t["step"], n["state"], n["code"]), ("failed", "failed", code), scenario)
            if code == "E_INSTALL_FAILED":
                self.assertIn("product:goamnezia", flow.state_text(n))
            self.assertEqual(self.w.fire_timers(), 1, scenario)
            self.assertEqual(self.w.leftovers(), [], scenario)
            self.assertFalse(os.path.exists(store.key_file(res["node"])))
            self.assertEqual(len(self.w.hooks.added), 0)
            store.save({"schema": 1, "nodes": []})
            os.unlink(self.w.R + "/.systemd-run.log")


class RollbackLeft(FlowCase):
    """A rollback that could not finish (goInstaller: status failed, «left»): no unenroll, the gateway keeps its key,
    the node «stuck» with E_ROLLBACK_FAILED and «left»; «Проверить снова» repeats the rollback and only after a full
    one unenrolls."""

    def rollbacks(self):
        with open(self.w.gi_calls) as f:
            return sum(1 for x in f if json.loads(x)["verb"] == "rollback")

    def test_rollback_left_then_retry(self):
        self.w.set_scenario(apply="die", rollback="left")
        res, ui = self.add()
        t = store.load_task(res["iid"])
        n = self.node(res["node"])
        self.assertEqual((t["step"], t.get("cleanup_code"), n["state"], n["code"]),
                         ("cleanup", "E_ROLLBACK_FAILED", "stuck", "E_ROLLBACK_FAILED"))
        self.assertEqual(flow.public(n)["left"], ["product:goamnezia"])
        self.assertEqual(self.w.fire_timers(), 0)                        # no unenroll
        self.assertIn("/usr/local/sbin/kaskad-node", self.w.leftovers())
        self.assertTrue(os.path.exists(store.key_file(res["node"])))    # the way in stays for the retry
        self.assertEqual(self.rollbacks(), 1)
        self.w.set_scenario(apply="die", rollback="ok")
        n = flow.retry(res["node"])
        t = store.load_task(res["iid"])
        self.assertEqual((t["step"], n["state"], n["code"]), ("failed", "failed", "E_INSTALL_DEAD"))
        self.assertEqual(flow.public(n)["left"], [])
        self.assertEqual(self.rollbacks(), 2)
        self.assertEqual(self.w.fire_timers(), 1)                        # the unenroll now
        self.assertEqual(self.w.leftovers(), [])
        self.assertFalse(os.path.exists(store.key_file(res["node"])))

    def test_kept_is_of_the_last_result(self):
        """Н-44: «kept» is W_LEFT of the LAST rollback — nothing of «left» twice; a full rollback with an empty W_LEFT
        clears it."""
        self.w.set_scenario(apply="die", rollback="left", kept=["product:goamnezia", "dir:/opt/goamnezia"])
        res, _ui = self.add()
        n = flow.public(self.node(res["node"]))
        self.assertEqual((n["left"], n["kept"]), (["product:goamnezia"], ["dir:/opt/goamnezia"]))
        self.w.set_scenario(apply="die", rollback="ok")
        n = flow.public(flow.retry(res["node"]))
        self.assertEqual((n["state"], n["left"], n["kept"]), ("failed", [], []))

    def test_retry_service_refused_keeps_the_halt(self):
        """Н-40: the marks of the halt go before the service starts; systemd refusing it — they come back (the node
        stays «stuck» with its way back, not «running» forever)."""
        self.w.set_scenario(apply="die", rollback="left")
        res, ui = self.add()

        def refuse(_runner, _iid):
            self.assertFalse(flow.halted(store.load_task(res["iid"])))
            raise flow.NodeError("E_SERVICE")
        with mock.patch.object(flow, "service_start", refuse), self.assertRaises(flow.NodeError):
            flow.retry(res["node"], runner=object())
        t = store.load_task(res["iid"])
        self.assertEqual((t["step"], t.get("cleanup_code")), ("cleanup", "E_ROLLBACK_FAILED"))
        self.assertTrue(flow.halted(t))
        self.assertEqual(self.node(res["node"])["state"], "stuck")


class Cancel(FlowCase):
    """The person says «нет» (the fingerprint, the line for root, «ставим?»): no record of the node is left, nothing on
    the node."""

    def test_no_at_the_questions(self):
        nodes_dir = os.path.dirname(store.node_dir("n-00000000"))
        for kw, answers in (({}, [2]), ({"yes": False}, [1, 2]), ({"auth": "key"}, [1, 2])):
            with self.assertRaises(KaskadError) as c:
                flow.add(nw.opts(**kw), nw.ui(answers), follow=True)
            self.assertEqual(c.exception.code, USAGE, kw)
            self.assertNotIsInstance(c.exception, flow.NodeError)
            self.assertEqual(store.load()["nodes"] if store.exists() else [], [], kw)
            self.assertEqual([x for x in os.listdir(nodes_dir) if x.startswith("n-")]
                             if os.path.isdir(nodes_dir) else [], [], kw)
            self.assertEqual(store.tasks(), [], kw)
            self.assertEqual(self.w.leftovers(), [], kw)

    def test_the_fingerprint_question_by_the_way_of_signing_in(self):
        # stand 3.3.7.22 §5: with the key the question spoke of the password that never goes
        for auth, key in (("password", "gw_nodes.ui.fp_q"), ("key", "gw_nodes.ui.fp_q_key")):
            for lang in ("ru", "en"):
                ui = nw.ui([2])                                       # «Нет — отменить» at the fingerprint
                with i18n.use_lang(lang):
                    with self.assertRaises(KaskadError):
                        flow.add(nw.opts(auth=auth, lang=lang), ui)
                    self.assertEqual(ui.asked, [tr(key)], (auth, lang))
        for lang, word in (("ru", "пароль"), ("en", "password")):
            text = tr("gw_nodes.ui.fp_q_key", lang)
            self.assertNotIn(word, text.lower())
            self.assertIn("authorized_keys", text)
            self.assertIn(word, tr("gw_nodes.ui.fp_q", lang).lower())


    def test_ctrl_c_at_the_question(self):
        ui = nw.ui()

        def choose(question, options, default=1, flag=None):
            if flag == "--yes":
                raise KeyboardInterrupt
            return 1
        ui.choose = choose
        with self.assertRaises(KeyboardInterrupt):
            flow.add(nw.opts(yes=False), ui, follow=True)
        self.assertEqual(store.load()["nodes"], [])
        self.assertEqual(self.w.leftovers(), [])


class NoFilesWithoutNodes(FlowCase):
    """п. 7: the files of nodes appear only with the first node."""

    def test_list_and_show_make_no_files(self):
        self.assertFalse(store.exists())
        self.assertEqual(store.load()["nodes"], [])
        self.assertEqual(store.tasks(), [])
        root = os.environ["KASKAD_ROOT"]
        found = []
        for d, dirs, files in os.walk(root):
            found += [os.path.join(d, x) for x in files + dirs if "nodes" in x or "exit-node" in x]
        self.assertEqual(found, [])
        self.assertFalse(os.path.exists(os.path.join(paths.systemd_dir(), flow.SYSTEMD_UNIT)))


class Window(FlowCase):
    """3.5: the window of the tag counts from the key (built after the questions), not from the start of «add»."""

    def test_slow_answers_do_not_eat_the_window(self):
        clock = self.clock

        class SlowUi(type(nw.ui())):
            def choose(ui, question, options, default=1, flag=None):
                clock[0] += 40 * 60                                  # 40 minutes over the terms
                return 1

        res = flow.add(nw.opts(fingerprint=self.w.fp, accept_terms=False, yes=True), SlowUi(), follow=False)
        t = store.load_task(res["iid"])
        obj, _err = __import__("kaskad.gw.nodes.kik", fromlist=["check"]).check(t["key"])
        self.assertEqual(obj["bind"]["expires"], t["expires"])
        self.assertGreaterEqual(t["created"], obj["products"][0]["terms"]["at"])
        self.assertGreaterEqual(t["expires"] - self.clock[0], flow.TAG_TTL - 60)


class IncidentChain(FlowCase):
    """Regression tests for self-E_ROLLBACK_PENDING, probe detection, and non-docker lock/space diagnostics."""

    def test_self_rollback_pending_runs_rollback_before_unenroll(self):
        calls = []
        orig = flow.agent_call

        def spy(sess, action, words=(), stdin=b"", tries=None):
            calls.append(action)
            if action == "install-result":
                doc = orig(sess, action, words, stdin, tries)
                doc["result"] = dict(doc["result"], status="refused", code="E_ROLLBACK_PENDING",
                                     rolled_back=False, detail={"iid": words[0]}, products=[])
                return doc
            return orig(sess, action, words, stdin, tries)

        with mock.patch.object(flow, "agent_call", spy):
            res, _ = self.add()
        n = self.node(res["node"])
        self.assertIn("install-rollback", calls)
        self.assertIn("unenroll", calls)
        self.assertLess(calls.index("install-rollback"), calls.index("unenroll"))
        self.assertEqual((n["state"], n["code"], n["enrolled"]), ("failed", "E_ROLLBACK_PENDING", False))
        self.assertTrue(n["detail"].get("rolled_back"))
        self.assertIn(res["iid"], flow.state_text(n))
        self.assertFalse(os.path.exists(store.key_file(res["node"])))
        self.assertEqual(self.w.fire_timers(), 1)
        self.assertEqual(self.w.leftovers(), [])

    def test_foreign_rollback_pending_does_not_rollback(self):
        other = "0123456789abcdef"
        calls = []
        orig = flow.agent_call

        def spy(sess, action, words=(), stdin=b"", tries=None):
            calls.append(action)
            if action == "install-result":
                doc = orig(sess, action, words, stdin, tries)
                doc["result"] = dict(doc["result"], status="refused", code="E_ROLLBACK_PENDING",
                                     rolled_back=False, detail={"iid": other}, products=[])
                return doc
            return orig(sess, action, words, stdin, tries)

        with mock.patch.object(flow, "agent_call", spy):
            res, _ = self.add()
        n = self.node(res["node"])
        self.assertNotIn("install-rollback", calls)
        self.assertIn("unenroll", calls)
        self.assertFalse(n["detail"].get("rolled_back"))
        self.assertIn("goinstall --install-key rollback --iid " + other, flow.state_text(n))

    def test_self_rollback_pending_stuck_when_rollback_has_left(self):
        orig = flow.agent_call

        def spy(sess, action, words=(), stdin=b"", tries=None):
            if action == "install-result":
                doc = orig(sess, action, words, stdin, tries)
                doc["result"] = dict(doc["result"], status="refused", code="E_ROLLBACK_PENDING",
                                     rolled_back=False, detail={"iid": words[0]}, products=[])
                return doc
            if action == "install-rollback":
                return {"ok": True, "code": "OK", "result": {"status": "failed", "code": "E_ROLLBACK_FAILED",
                                                              "detail": {"left": ["svc:amnezia-awg3"]}, "warnings": []}}
            return orig(sess, action, words, stdin, tries)

        with mock.patch.object(flow, "agent_call", spy):
            res, _ = self.add()
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["code"], n["enrolled"]), ("stuck", "E_ROLLBACK_FAILED", True))
        self.assertEqual(n["left"], ["svc:amnezia-awg3"])

    def test_self_rollback_pending_no_such_or_none_not_marked_rolled_back(self):
        orig = flow.agent_call
        for rb_reply in ({"ok": False, "code": "E_NO_SUCH", "message": "gone"},
                         {"ok": True, "code": "OK", "result": None}):
            def spy(sess, action, words=(), stdin=b"", tries=None, _rb=rb_reply):
                if action == "install-result":
                    doc = orig(sess, action, words, stdin, tries)
                    doc["result"] = dict(doc["result"], status="refused", code="E_ROLLBACK_PENDING",
                                         rolled_back=False, detail={"iid": words[0]}, products=[])
                    return doc
                if action == "install-rollback":
                    return _rb
                return orig(sess, action, words, stdin, tries)

            with mock.patch.object(flow, "agent_call", spy):
                res, _ = self.add()
            n = self.node(res["node"])
            self.assertFalse(n["detail"].get("rolled_back"), rb_reply)
            self.assertIn("goinstall --install-key rollback --iid " + res["iid"], flow.state_text(n))
            store.save({"schema": 1, "nodes": []})
            os.unlink(self.w.R + "/.systemd-run.log")

    def test_self_rollback_pending_already_rolled_back(self):
        calls = []
        orig = flow.agent_call

        def spy(sess, action, words=(), stdin=b"", tries=None):
            calls.append(action)
            if action == "install-result":
                doc = orig(sess, action, words, stdin, tries)
                doc["result"] = dict(doc["result"], status="refused", code="E_ROLLBACK_PENDING",
                                     rolled_back=True, detail={"iid": words[0]}, products=[])
                return doc
            return orig(sess, action, words, stdin, tries)

        with mock.patch.object(flow, "agent_call", spy):
            res, _ = self.add()
        n = self.node(res["node"])
        self.assertNotIn("install-rollback", calls)
        self.assertTrue(n["detail"].get("rolled_back"))
        self.assertNotIn("goinstall --install-key rollback", flow.state_text(n))

    def test_install_rollback_falls_back_when_pkg_removed(self):
        from kaskad.gw.nodes import agent
        iid = "7f3a9c21d4e85b60"
        self.w.goinstall()
        with mock.patch.object(agent, "ROOT", self.w.R):
            argv = agent._installer_argv(iid, "rollback")
        self.assertIsNotNone(argv)
        self.assertIn(self.w.R + "/usr/local/bin/goinstall", argv)
        self.assertEqual(argv[-5:], ["--install-key", "rollback", "--iid", iid, "--json"])
        os.unlink(self.w.R + "/usr/local/bin/goinstall")
        os.symlink("/bin/true", self.w.R + "/usr/local/bin/goinstall")
        with mock.patch.object(agent, "ROOT", self.w.R):
            self.assertIsNone(agent._installer_argv(iid, "rollback"))

    def test_non_docker_lock_and_space_diagnostics(self):
        from kaskad.panel import nodes as panel_nodes
        orig = flow.agent_call

        for step, cause, want_diag in (("cert", "lock", "E_INSTALL_LOCK"),
                                       ("site", "space", "E_INSTALL_SPACE")):
            def spy(sess, action, *args, _cause=cause, **kwargs):
                doc = orig(sess, action, *args, **kwargs)
                if action == "install-result":
                    doc["install_failure"] = _cause
                return doc

            self.w.set_scenario(apply="failed:" + step)
            with mock.patch.object(flow, "agent_call", spy):
                res, _ = self.add()
            n = self.node(res["node"])
            row = panel_nodes._row(n)
            self.assertEqual(n["detail"]["step"], step + ":" + cause)
            self.assertEqual(row["diagnostic"], want_diag)
            self.assertIn(step, row["text"])
            self.assertIn(want_diag, row["support"])
            store.save({"schema": 1, "nodes": []})
            os.unlink(self.w.R + "/.systemd-run.log")

        # Structured detail.reason works directly from result.json too.
        self.w.set_scenario(apply="failed:cert")
        res_base, _ = self.add()
        task = store.load_task(res_base["iid"])
        sess = mock.Mock()
        raw = {"contract": 1, "iid": res_base["iid"], "status": "failed", "code": "E_INSTALL_FAILED",
               "message": "fail", "detail": {"product": "govless", "step": "cert", "reason": "apt_lock"},
               "changed": True, "rolled_back": True, "replayed": False, "bind": {"tag": task["tag"]},
               "installer": {"id": "goinstaller", "version": "1.3.6"},
               "node": {"os": "ubuntu-24.04", "arch": "amd64", "mem_mb": 1968},
               "shield": None, "products": [], "warnings": []}
        with mock.patch.object(flow, "agent_call", return_value={"ok": True, "code": "OK", "result": raw}):
            parsed = flow.fetch_result(sess, task)
        self.assertEqual(parsed["detail"]["step"], "cert:lock")
        self.assertEqual(flow.install_code(parsed["code"], parsed["detail"]), "E_INSTALL_LOCK")
        self.assertEqual(flow.install_code("E_INSTALL_FAILED", {"product": "govless", "step": "docker:lock"}),
                         "E_INSTALL_LOCK")

    def test_probe_pending_rollback_refuses_before_what_and_not_caps_old(self):
        pend = "0123456789abcdef"
        ik = self.w.R + "/opt/go-installer/install-key/" + pend
        os.makedirs(ik, exist_ok=True)
        with open(ik + "/journal.json", "w") as f:
            f.write("{}")
        with self.assertRaises(flow.NodeError) as cm:
            self.add()
        self.assertEqual(cm.exception.ncode, "E_ROLLBACK_PENDING")
        self.assertEqual(cm.exception.detail.get("iid"), pend)
        self.assertIn("goinstall --install-key rollback --iid " + pend, str(cm.exception))
        __import__("shutil").rmtree(self.w.R + "/opt/go-installer/install-key")

        # Partial goamnezia with caps empty -> E_PARTIAL_INSTALL (not E_CAPS_OLD).
        info = {"products": {"goamnezia": "unknown"}, "caps": {"goinstaller": "ok", "products": {}},
                "pending_rollback": None, "partial_products": ["goamnezia"]}
        self.assertEqual(flow.take_why(info, ["goamnezia"]), ("E_PARTIAL_INSTALL", {"product": "goamnezia"}))
        info_pend = dict(info, pending_rollback=pend)
        self.assertEqual(flow.take_why(info_pend, ["goamnezia"]), ("E_ROLLBACK_PENDING", {"iid": pend}))


if __name__ == "__main__":
    unittest.main()
