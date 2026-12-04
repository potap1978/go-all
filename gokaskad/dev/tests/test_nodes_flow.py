"""The whole «add an exit node» offline (SPEC-exit-node-install-key Ш1–Ш11, 3.3–3.5, К13.3; §7.4 п. 4–7): the gateway
side for real (kaskad.gw.nodes.flow, sshc, pkg, store), ssh replaced by tests/fixtures/nodes/fake_ssh.py (the host key,
the password by SSH_ASKPASS, the forced command, injected drops), the node a sandbox directory with the real mediator,
goInstaller a stub with the real shapes of its answers.

п. 4 — no root password, GitHub key, ``exits[].key`` or ``access`` in the journals, the files of the task, the answers
and the arguments and environment of the processes; п. 5 — 30 failures in a row on Ш6 and Ш9 and the installation
ends; a drop after install-start starts no second run; п. 6 — a refusal at Ш4 leaves nothing of the gateway on the
node, a refusal at Ш8 — after Ш11 no user kaskad, no mediator, no directories of К6; п. 7 — no files of nodes until a
node is added."""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from kaskad.errors import KaskadError
from kaskad.gw import awgengine
from kaskad.gw.nodes import flow, sshc, store
from tests import nodes_world as nw

AGENT_LEFT = ["/usr/local/sbin/kaskad-node", "/etc/kaskad-node", "/etc/sudoers.d/kaskad-node", "/home/kaskad",
              "/var/lib/kaskad-node", "/.user-kaskad"]


def _short_tmp():
    """A short directory: the control sockets of ssh live under it (sun_path ≤ 104 bytes on macOS)."""
    return tempfile.mkdtemp(prefix="kn-", dir="/tmp" if len(tempfile.gettempdir()) > 30 else None)


class FlowCase(unittest.TestCase):

    def setUp(self):
        self.base = _short_tmp()
        self.addCleanup(shutil.rmtree, self.base, True)
        env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base + "/g"})
        env.start()
        self.addCleanup(env.stop)
        auto = mock.patch.object(awgengine, "AUTO", False)
        auto.start()
        self.addCleanup(auto.stop)
        self.w = nw.NodeWorld(self.base + "/w")
        for p in self.w.patches():
            p.start()
            self.addCleanup(p.stop)
        self.clock = [time.time()]
        self.on_sleep = []
        for name, fn in (("_now", lambda: self.clock[0]), ("_sleep", self._sleep)):
            p = mock.patch.object(flow, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.outputs = []

    def _sleep(self, s):
        self.clock[0] += max(s, 0.01)
        for fn in list(self.on_sleep):
            fn()

    def add(self, ui=None, **kw):
        ui = ui or nw.ui()
        res = flow.add(nw.opts(**kw), ui, follow=True)
        self.outputs.append(json.dumps(res))
        return res, ui

    def node(self, nid):
        n = store.must(store.load(), nid)
        self.outputs.append(json.dumps(flow.public(n), ensure_ascii=False))
        return n

    # ── п. 4: secrets nowhere ───────────────────────────────────────────

    def haystack(self, ui=None):
        """Everything the gateway left to read: its files (the journal, the nodes, the tasks), the arguments and the
        environment of every ssh, what was said on the screen, the answers of the commands."""
        parts = [self.w.calls_text(), "\n".join(self.outputs)]
        try:
            with open(self.w.gi_calls) as f:
                parts.append(f.read())
        except OSError:
            pass
        for top in (self.base + "/g",):
            for d, _dirs, files in os.walk(top):
                for n in files:
                    p = os.path.join(d, n)
                    if os.path.islink(p) or not os.path.isfile(p):
                        continue
                    with open(p, "rb") as f:
                        parts.append(f.read().decode("utf-8", "replace"))
        if ui is not None:
            parts.append("\n".join(ui.said))
            parts.append("\n".join(ui.asked))
        return "\n".join(parts)

    def assertNoSecrets(self, ui=None, access=()):
        hay = self.haystack(ui)
        needles = {"root password": nw.PASSWORD, "GitHub key": nw.GH_KEY}
        for i, (text, _g) in enumerate(self.w.hooks.added):
            needles["exits[%d].key" % i] = text
            for line in text.splitlines():
                if line.startswith(("PrivateKey", "PresharedKey")):
                    needles["exits[%d] %s" % (i, line.split()[0])] = line.split(" = ", 1)[1]
            if text.startswith("vless://"):
                needles["exits[%d] uuid" % i] = text.split("@")[0]
        for i, a in enumerate(access):
            needles["access[%d]" % i] = a
        self.assertTrue(len(needles) > 2)
        for what, s in needles.items():
            self.assertNotIn(s, hay, what)


class BeforeTheSsh(FlowCase):
    """What can be said before any ssh — said there: the values the person typed (Н-39) and a helper of the password
    that cannot run (Н-34); nothing is pinned, no record, no keyscan answer is needed."""

    def assertRefusedEarly(self, code, path=None, **kw):
        with self.assertRaises(flow.NodeError) as cm:
            self.add(**kw)
        self.assertEqual(cm.exception.ncode, code)
        if path:
            self.assertEqual(cm.exception.detail, {"path": path})
        self.assertEqual(self.w.calls_text(), "")                      # not one ssh: no password left
        self.assertEqual(store.load()["nodes"], [])
        return cm.exception

    def test_ports_out_of_range(self):
        e = self.assertRefusedEarly("E_KEY_FIELD_VALUE", "products[0].panel_port", products=["govless"],
                                    gv_mode="lite", gv_panel_port=22)
        self.assertIn("--gv-panel-port", str(e))
        self.assertRefusedEarly("E_KEY_FIELD_VALUE", "products[0].sub_port", products=["govless"], gv_mode="lite",
                                gv_sub_port=70000)
        self.assertRefusedEarly("E_KEY_FIELD_VALUE", "products[0].profiles[1].port", ga_profiles=[
            {"profile": "awg2", "line": "2.0", "port": 443, "preset": "default"},
            {"profile": "awg1", "line": "1.5", "port": 0, "preset": "router"}])
        self.assertRefusedEarly("E_KEY_FIELD_VALUE", "products[1].panel_port", products=["goamnezia", "govless"],
                                gv_mode="pro", domain="vpn.example.com", gv_panel_port=80)
        self.assertRefusedEarly("E_KEY_FIELD_VALUE", "products[0].dns", ga_dns=["1.1.1.1", "8.8.8.8", "9.9.9.9"])

    def test_good_ports_pass(self):
        res, _ui = self.add(products=["govless"], gv_mode="lite", gv_panel_port=1024, gv_sub_port=65535)
        self.assertEqual(self.node(res["node"])["state"], "ready")

    def test_helper_not_executable(self):
        bad = os.path.join(self.base, "askpass-0644")
        with open(bad, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(bad, 0o644)
        with mock.patch.object(sshc, "ASKPASS", bad):
            self.assertRefusedEarly("E_ASKPASS")
            with self.assertRaises(sshc.SshError) as cm:               # and the session itself refuses it too
                sshc.Session(nw.HOST, 22, "root", os.path.join(self.base, "kh"), "ssh-ed25519",
                             os.path.join(self.base, "ctl"), password=nw.PASSWORD)
            self.assertEqual(cm.exception.code, "E_ASKPASS")


class EndToEnd(FlowCase):

    def test_lite_v4_v6(self):
        res, ui = self.add(families=[4, 6])
        t = store.load_task(res["iid"])
        self.assertEqual(t["step"], "done")
        self.assertEqual(t["plan"], 2)              # round 16 Н-128: the task knows how many exits it sets up (v4 + v6)
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["code"], n["enrolled"], n["bound"]), ("ready", None, True, True))
        # owner 17.11: a new node without a profile named gets AmneziaWG 3.1 (awg3), not 2.0
        self.assertEqual([e["name"] for e in n["exits"]],
                         ["k-%s-awg3-v4" % res["iid"][:8], "k-%s-awg3-v6" % res["iid"][:8]])
        self.assertEqual([e["where"].split(" · ")[0] for e in n["exits"]], ["AmneziaWG 3.1", "AmneziaWG 3.1"])
        self.assertTrue(all(e["id"] for e in n["exits"]))
        self.assertEqual(len(self.w.hooks.added), 2)
        self.assertIn("Endpoint = [%s]:443" % nw.ADDR6, self.w.hooks.added[1][0])
        self.assertEqual(len(self.w.systemd_runs()), 1)
        # on the node: the mediator and the user kaskad stay (the node is ours); the root's line, the check and the
        # package (with the result and its secrets) are gone
        self.assertEqual(self.w.leftovers(), AGENT_LEFT)
        self.assertFalse(os.path.exists(self.w.R + "/var/lib/kaskad-node/pkg/" + res["iid"]))
        # the gateway's copy of the package is gone too; the record of the node stays
        self.assertFalse(os.path.exists(store.pkg_dir(res["iid"])))
        self.assertEqual(nw.mode_of(store.key_file(res["node"])), 0o600)
        self.assertEqual(nw.mode_of(store.node_dir(res["node"])), 0o700)
        self.assertNoSecrets(ui)

    def test_ssh_of_the_gateway(self):
        """К13.3: one host key pinned in a known_hosts of the node; StrictHostKeyChecking=yes; the password only by
        SSH_ASKPASS; kaskad by its key; the remote words are ours."""
        res, _ui = self.add()
        calls = [json.loads(x) for x in self.w.calls_text().splitlines()]
        work = [c for c in calls if "-O" not in c["argv"]]
        self.assertTrue(work)
        for c in work:
            a = c["argv"]
            self.assertIn("StrictHostKeyChecking=yes", a)
            self.assertIn("UserKnownHostsFile=" + store.known_hosts(res["node"]), a)
            self.assertIn("GlobalKnownHostsFile=/dev/null", a)
            self.assertNotIn(nw.PASSWORD, json.dumps(c))
            # (PWD, SHLVL — the /bin/sh of the wrapper, LC_CTYPE — Python's locale coercion in the fake ssh, __CF… — macOS)
            self.assertLessEqual(set(c["env"]) - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE", "PWD", "SHLVL"},
                                 {"PATH", "LANG", "HOME", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE", "DISPLAY",
                                  "KASKAD_ASKPASS_SOCK"})
        roots = [c for c in work if c["argv"][c["argv"].index("-l") + 1] == "root"]
        kaskads = [c for c in work if c["argv"][c["argv"].index("-l") + 1] == "kaskad"]
        self.assertTrue(roots and kaskads)
        self.assertTrue(all(c["argv"][-2:] == ["bash", "-s"] for c in roots))
        self.assertTrue(all("SSH_ASKPASS" not in c["env"] for c in kaskads))
        with open(store.known_hosts(res["node"])) as f:
            pinned = f.read().splitlines()
        self.assertEqual(pinned, ["%s ssh-ed25519 %s" % (nw.HOST, self.w.blob)])
        # the askpass socket is gone once root is closed
        self.assertEqual([x for x in os.listdir(store.ctl_dir(res["node"])) if x.startswith("ask")], [])
        # Н-34: the helper is the file of the delivery (0755, no secret), never written under /run or /tmp (noexec on
        # Ubuntu: ssh got rc 126 and the password never left); it stays after the session
        helpers = set(c["env"].get("SSH_ASKPASS") for c in roots if "SSH_ASKPASS" in c["env"])
        self.assertEqual(helpers, {sshc.ASKPASS})
        self.assertFalse(sshc.ASKPASS.startswith(("/run/", os.environ["KASKAD_ROOT"])))   # not written at run time
        self.assertTrue(os.access(sshc.ASKPASS, os.X_OK))
        with open(sshc.ASKPASS) as f:
            self.assertNotIn(nw.PASSWORD, f.read())

    def test_changed_host_key_refused(self):
        """The fingerprint the person was shown is checked; a key that changed later — E_SSH_HOSTKEY, no password."""
        with self.assertRaises(flow.NodeError) as cm:
            self.add(fingerprint="SHA256:" + "A" * 43)
        self.assertEqual(cm.exception.ncode, "E_SSH_HOSTKEY")
        self.assertEqual(self.w.calls_text(), "")                      # not one ssh: no password left
        ui = nw.ui(answers=[2])                                         # «Нет» to the fingerprint
        with self.assertRaises(KaskadError):
            flow.add(nw.opts(), ui)
        self.assertEqual(self.w.calls_text(), "")
        self.assertIn(self.w.fp, " ".join(ui.said))

    def test_domain_access_shown_once(self):
        shown = []

        def person_looks():
            t = next((x for x in store.tasks() if x["step"] == "access"), None)
            if t is not None and not shown:
                shown.append(flow.show_access(t["iid"], ui))

        ui = nw.ui()
        self.on_sleep.append(person_looks)
        res, _ui = self.add(ui=ui, ga_mode="lite_site", domain="vpn.example.com", families=[4])
        self.assertEqual(shown, [True])
        pw = "Pw-fake-%s" % res["iid"][:6]
        self.assertEqual(sum(pw in x for x in ui.shown), 1)             # once, through show_secret only
        self.assertEqual(sum("https://vpn.example.com/panel-x/" in x for x in ui.shown), 1)
        t = store.load_task(res["iid"])
        self.assertEqual((t["step"], t.get("access_shown"), t.get("access_lost")), ("done", True, False))
        self.assertFalse(flow.show_access(res["iid"], ui))                # never twice
        self.assertEqual(self.node(res["node"])["state"], "ready")
        self.assertFalse(os.path.exists(self.w.R + "/var/lib/kaskad-node/pkg/" + res["iid"]))
        self.assertNoSecrets(ui, access=[pw, "https://vpn.example.com/panel-x/"])

    def test_access_not_looked_at_is_dropped(self):
        res, ui = self.add(ga_mode="lite_site", domain="vpn.example.com", families=[4])
        t = store.load_task(res["iid"])
        self.assertEqual((t["step"], t["access_lost"]), ("done", True))
        self.assertGreaterEqual(self.clock[0] - t["created"], flow.ACCESS_WAIT)
        self.assertFalse(os.path.exists(self.w.R + "/var/lib/kaskad-node/pkg/" + res["iid"]))
        self.assertNoSecrets(ui, access=["Pw-fake-%s" % res["iid"][:6]])

    def test_replayed_without_access(self):
        """К0 п. 10: a repeat gives no entry of the panel — the person is told what to do."""
        self.w.set_scenario(replayed=True)
        res, ui = self.add(ga_mode="lite_site", domain="vpn.example.com", families=[4])
        t = store.load_task(res["iid"])
        self.assertEqual((t["step"], t["access_n"], t["access_lost"]), ("done", 0, True))

    def test_govless_and_goamnezia(self):
        res, ui = self.add(products=["goamnezia", "govless"], gv_mode="pro", domain="vpn.example.com",
                           families=[4, 6])
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(len(self.w.hooks.added), 4)
        self.assertTrue(self.w.hooks.added[2][0].startswith("vless://"))
        self.assertNoSecrets(ui)

    def test_the_window_default_installs_both_products(self):
        """Owner 14.11: the window «Добавить ноду выхода» has both products chosen (the wizard promises «Kaskad сам
        поставит goAmnezia Pro и goVLESS»). Its answer by «Поставить» with nothing changed but «Нет домена» (Reality —
        the literal tests/test_22a_ui.py holds the window to) goes the whole way: the options, the key, goInstaller,
        four exits — an IPv4 and an IPv6 one of each product — in the pool and in the record of the node."""
        from kaskad.gw.nodes import web
        value = {"products": ["goamnezia", "govless"], "ga_mode": "lite", "gv_mode": "lite", "domain": None,
                 "families": None, "group": None, "shield": {"scan": True, "vk": True}, "gv_panel_port": None,
                 "gv_sub_port": None, "ga_port": None, "ga_dns": None, "addr4": None, "addr6": None, "accept_terms": True}
        o = web.what_opts(value, {"v4": [nw.HOST], "v6": [nw.ADDR6], "products": {}})
        self.assertEqual((o["products"], o["families"], o["gv_mode"], o["domain"]),
                         (["goamnezia", "govless"], [4, 6], "lite", None))
        res, ui = self.add(**o)
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(sorted(p["id"] for p in n["products"]), ["goamnezia", "govless"])
        self.assertEqual(sorted((e["kind"], e["family"]) for e in n["exits"]),
                         [("awg", 4), ("awg", 6), ("vless", 4), ("vless", 6)])
        self.assertEqual(sorted(e["name"].split("-", 2)[2] for e in n["exits"]), ["awg3-v4", "awg3-v6", "vless-v4", "vless-v6"])
        self.assertEqual(len(self.w.hooks.added), 4)
        self.assertEqual(store.load_task(res["iid"])["plan"], 4)             # «Ставим 4 выхода»
        self.assertNoSecrets(ui)

    def test_leg_down(self):
        self.w.hooks_alive = False
        hooks = flow.HOOKS
        hooks.alive = False
        res, ui = self.add()
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["code"]), ("leg_down", "E_LEG_DOWN"))
        self.assertEqual(len(n["exits"]), 1)                          # the exit is there, marked
        hooks.alive = True
        n = flow.retry(res["node"])
        self.assertEqual((n["state"], n["code"]), ("ready", None))

    def test_exit_add_failed_then_retry(self):
        flow.HOOKS.fail_add = True
        res, ui = self.add()
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["code"]), ("exit_add_failed", "E_EXIT_ADD"))
        self.assertEqual(store.load_task(res["iid"])["step"], "exits")
        flow.HOOKS.fail_add = False
        flow.retry(res["node"])
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(len(flow.HOOKS.added), 1)
        self.assertEqual(store.load_task(res["iid"])["step"], "done")

    def test_the_node_names_its_exit_before_the_pool_has_it(self):
        """Н-104 (круг 14): an exit's line was in the pool seconds before the node's record listed it — «Все выходы»
        showed a lone «не проверен» exit outside the node. Now the record names the coming id first: at each
        ``exit_add`` the owners of the pool already know it; the record ends with the ids the pool gave."""
        hooks, seen = flow.HOOKS, []
        real = hooks.exit_add

        def spy(text, group):
            want = hooks.coming(text)[0]
            seen.append((want, (store.owners().get(want) or {}).get("kind")))
            return real(text, group)
        with mock.patch.object(hooks, "exit_add", spy):
            res, _ui = self.add(products=["goamnezia", "govless"], gv_mode="pro", domain="vpn.example.com", families=[4, 6])
        self.assertEqual(len(seen), 4)
        self.assertEqual([k for _i, k in seen], ["node"] * 4, seen)
        n = self.node(res["node"])
        self.assertEqual([e["id"] for e in n["exits"]], [i for i, _k in seen])
        self.assertEqual(set(store.owners()), set(i for i, _k in seen))

    def test_a_refused_exit_leaves_no_coming_id(self):
        """Н-104: the pool refuses the key — the coming id does not stay in the record of the node."""
        flow.HOOKS.fail_add = True
        res, _ui = self.add()
        n = self.node(res["node"])
        self.assertEqual((n["state"], n.get("exits") or []), ("exit_add_failed", []))
        self.assertEqual(store.owners(), {})

    def test_same_node_again(self):
        """7.4 п. 8 offline: «Добавить» the same node again — E_PRODUCT_PRESENT before any password or ssh; another
        product — «уже добавлена»; a refused node is added anew in place of its record."""
        res, ui = self.add()
        before = self.w.calls_text()
        with self.assertRaises(flow.NodeError) as cm:
            self.add()
        self.assertEqual(cm.exception.ncode, "E_PRODUCT_PRESENT")
        self.assertIn("goAmnezia Pro", str(cm.exception))
        with self.assertRaises(KaskadError) as cm:
            self.add(products=["govless"], gv_mode="pro", domain="vpn.example.com")
        self.assertIn(res["node"], str(cm.exception))
        self.assertEqual(self.w.calls_text(), before)
        self.assertEqual(len(store.load()["nodes"]), 1)
        # Н-37: «уже добавлена» with its own code, as the other refusals
        self.assertEqual(getattr(cm.exception, "ncode", None), "E_NODE_PRESENT")
        # backlog 3.3.7.24: named as the panel names it (no name — its address); the id only in the CLI's command
        self.assertEqual(cm.exception.data["detail"], {"host": nw.HOST, "node": res["node"], "name": nw.HOST})

    def test_refused_node_added_again(self):
        self.w.facts(mem_kb=976 * 1024)
        with self.assertRaises(flow.NodeError):
            self.add()
        old = store.load()["nodes"][0]["id"]
        self.w.facts()
        res, ui = self.add()
        self.assertEqual([n["id"] for n in store.load()["nodes"]], [res["node"]])
        self.assertNotEqual(res["node"], old)
        self.assertFalse(os.path.exists(store.node_dir(old)))
        self.assertEqual(self.node(res["node"])["state"], "ready")

    def test_delete_while_the_entry_waits(self):
        """A node whose entry of the panel nobody looked at yet (the service sleeps in «access»): delete — the service
        stopped, the node unenrolled (the result with the entry goes with /var/lib/kaskad-node)."""
        res = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com"), nw.ui(), follow=False)
        t = flow.run(res["iid"], stop="access")
        self.assertEqual(t["step"], "access")
        runner = mock.Mock()
        store.update_node(res["node"], state="installing")
        with self.assertRaises(flow.ConflictError):                   # a step being done: no delete
            flow.delete(res["node"], runner=runner)
        store.update_node(res["node"], state="ready")
        with mock.patch("kaskad.gw.ops.exit_del"):
            out = flow.delete(res["node"], runner=runner)
        self.assertIsNone(out["manual"])
        self.assertIn(mock.call(["systemctl", "disable", "--now", flow.UNIT % res["iid"]], timeout=60),
                      runner.run.call_args_list)
        self.assertFalse(os.path.exists(self.w.R + "/var/lib/kaskad-node"))
        self.assertIsNone(store.load_task(res["iid"]))
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])

    def test_delete_unenrolls(self):
        res, ui = self.add()
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            out = flow.delete(res["node"])
        self.assertEqual(dl.call_count, 1)
        self.assertIsNone(out["manual"])
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])
        self.assertEqual(store.load()["nodes"], [])


if __name__ == "__main__":
    unittest.main()
