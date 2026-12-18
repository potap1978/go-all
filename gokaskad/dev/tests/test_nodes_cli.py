"""``kaskadctl gw exit-node add|list|show|retry|del|run`` (SPEC-exit-node-install-key §7.2 п. 7): flags for scripts,
the root password only from a hidden prompt or one line of stdin (never an argument), a question without a terminal —
a refusal with the flag to give; the task as the service ``kaskad-exit-node@<iid>``; answers without secrets."""

import contextlib
import io
import json
import os
import re
import shutil
import time
from unittest import mock

from kaskad import paths
from kaskad.gw import cli_nodes
from kaskad.gw.nodes import flow, store
from kaskad.i18n import tr
from tests import nodes_world as nw
from tests.test_gw_ops import CliGwCase
from tests.test_nodes_flow import _short_tmp


class NodeCli(CliGwCase):

    def setUp(self):
        super().setUp()
        base = _short_tmp()
        self.addCleanup(shutil.rmtree, base, True)
        self.nw = nw.NodeWorld(base + "/w")
        for p in self.nw.patches():
            p.start()
            self.addCleanup(p.stop)
        self.clock = [time.time()]
        # the fake systemd learns templates as systemd has them: «name@inst.service» is the file «name@.service»
        sysd, real = self.w.sysd, self.w.sysd._file
        sysd._file = lambda name: real(re.sub(r"@[^.@]+\.service$", "@.service", name))

        def sleep(s):
            self.clock[0] += max(s, 0.01)
        for name, fn in (("_now", lambda: self.clock[0]), ("_sleep", sleep)):
            p = mock.patch.object(flow, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def cli(self, *argv, stdin=""):
        with mock.patch("sys.stdin", io.StringIO(stdin)):
            return self.run_cli(*argv)

    def add_argv(self, *extra):
        return ("gw", "exit-node", "add", nw.HOST, "--product", "goamnezia", "--ga-mode", "lite", "--family", "4",
                "--fingerprint", self.nw.fp, "--password-stdin", "--yes", "--accept-terms") + extra

    def test_add_as_a_service(self):
        rc, out, err = self.cli(*self.add_argv("--no-wait", "--json"), stdin=nw.PASSWORD + "\n")
        self.assertEqual(rc, 0, out + err)
        doc = json.loads(out)
        n = doc["node"]
        self.assertEqual((doc["ok"], n["state"], n["access"]), (True, "transfer", None))
        self.assertIn(self.nw.fp, err)                                 # the fingerprint said before the password
        unit = os.path.join(paths.systemd_dir(), flow.SYSTEMD_UNIT)
        with open(unit) as f:
            self.assertIn(" gw exit-node run %i\n", f.read())
        ran = [c[0] for c in self.w.runner.calls]
        self.assertIn(["systemctl", "enable", "--now", flow.UNIT % n["iid"]], ran)
        self.assertTrue(self.w.sysd.units[flow.UNIT % n["iid"]]["enabled"])     # a reboot starts it again
        # the service itself
        rc, out, err = self.cli("gw", "exit-node", "run", n["iid"])
        self.assertEqual(rc, 0, out + err)
        self.assertIn(["systemctl", "disable", flow.UNIT % n["iid"]], [c[0] for c in self.w.runner.calls])
        rc, doc, err = self.run_json("gw", "exit-node", "show", n["id"])
        self.assertEqual((doc["node"]["state"], doc["node"]["step"], doc["node"]["access"]), ("ready", "done", None))
        rc, doc, err = self.run_json("gw", "exit-node", "list")
        self.assertEqual([x["id"] for x in doc["nodes"]], [n["id"]])
        rc, out, err = self.cli("gw", "exit-node", "list")
        self.assertIn("k-%s-awg3-v4" % n["iid"][:8], out)              # owner 17.11: AmneziaWG 3.1 by default
        hay = out + err + json.dumps(doc) + self.log() + self.nw.calls_text()
        for secret in [nw.PASSWORD, nw.GH_KEY] + [t for t, _g in self.nw.hooks.added]:
            self.assertNotIn(secret, hay)
        self.assertTrue(self.nw.hooks.added)

    def test_foreground_add(self):
        rc, out, err = self.cli(*self.add_argv("--foreground", "--json"), stdin=nw.PASSWORD + "\n")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(json.loads(out)["node"]["state"], "ready")

    def test_foreground_with_a_domain_without_terminal(self):
        """--foreground in JSON: the entry of the panel is never printed — dropped at once, told «не получен»."""
        rc, out, err = self.cli(*self.add_argv("--foreground", "--json", "--ga-mode", "lite_site", "--domain",
                                               "vpn.example.com"), stdin=nw.PASSWORD + "\n")
        self.assertEqual(rc, 0, out + err)
        doc = json.loads(out)
        self.assertEqual((doc["node"]["state"], doc["node"]["access"]), ("ready", "lost"))
        self.assertNotIn("Pw-fake", out + err)
        t = store.load_task(doc["node"]["iid"])
        self.assertEqual((t["step"], t["access_lost"]), ("done", True))

    def test_password_never_an_argument(self):
        rc, out, err = self.cli("gw", "exit-node", "add", nw.HOST, "--password", nw.PASSWORD)
        self.assertEqual(rc, 2)
        self.assertFalse(store.exists())
        rc, out, err = self.cli(*self.add_argv(), stdin="\n")         # an empty line: no password
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.nw.calls_text(), "")

    def test_no_terminal_no_questions(self):
        rc, out, err = self.cli("gw", "exit-node", "add", nw.HOST, "--product", "goamnezia", "--family", "4",
                                "--password-stdin", stdin=nw.PASSWORD + "\n")
        self.assertNotEqual(rc, 0)
        self.assertIn("--fingerprint", err)                           # the flag to give is named
        self.assertFalse(store.exists())                               # nothing written before the fingerprint
        self.assertEqual(self.nw.calls_text(), "")                    # and no ssh at all
        rc, out, err = self.cli(*[a for a in self.add_argv() if a != "--yes"], stdin=nw.PASSWORD + "\n")
        self.assertNotEqual(rc, 0)
        self.assertIn("--yes", err)
        self.assertEqual(self.nw.leftovers(), [])                     # refused at the question: the node clean
        self.assertEqual(store.load()["nodes"], [])                    # no answer — as «нет»: no record left
        self.assertEqual(store.tasks(), [])

    def test_numbered_questions(self):
        ui = cli_nodes.CliUi(mock.Mock(json=False, password_stdin=False))
        err = io.StringIO()
        with mock.patch.object(cli_nodes, "_tty", lambda: True), mock.patch("sys.stdin", io.StringIO("3\n\n")), \
                contextlib.redirect_stderr(err):
            self.assertEqual(ui.choose("Продолжить?", ["Да", "Нет"], default=2), 2)
        self.assertIn("Продолжить?\n 1) Да\n 2) Нет\nВыбор [2]: ", err.getvalue())

    def test_refused_node_text(self):
        self.nw.facts(mem_kb=1799 * 1024)
        rc, out, err = self.cli(*self.add_argv("--json"), stdin=nw.PASSWORD + "\n")
        self.assertNotEqual(rc, 0)
        rc, doc, err = self.run_json("gw", "exit-node", "list")
        n = doc["nodes"][0]
        self.assertEqual((n["state"], n["code"]), ("refused", "E_MEM_LOW"))
        self.assertIn("1799", n["text"])
        self.assertIn("1800", n["text"])
        rc, out, err = self.cli("gw", "exit-node", "del", n["id"], "--yes", "--json")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(store.load()["nodes"], [])

    def test_rollback_left_said_with_the_way_back(self):
        """A node «stuck» because its rollback did not finish: show lists what is left and says «Проверить снова» —
        not the commands to remove the way in of Kaskad (the retry needs it)."""
        self.nw.set_scenario(apply="die", rollback="left")
        rc, out, err = self.cli(*self.add_argv("--foreground"), stdin=nw.PASSWORD + "\n")
        nid = store.load()["nodes"][0]["id"]
        self.assertEqual(store.load()["nodes"][0]["state"], "stuck")
        rc, out, err = self.cli("gw", "exit-node", "show", nid)
        self.assertIn(tr("gw_nodes.ui.left_line", what="product:goamnezia"), out)
        self.assertIn(tr("gw_nodes.ui.rollback_left", node=nid), out)
        self.assertIn("kaskadctl gw exit-node retry " + nid, out)              # Н-38: the command, not a button
        self.assertNotIn(tr("gw_nodes.manual"), out)

    def retry_service(self, delay=0.3):
        """The service of «Проверить снова» as systemd starts it: a moment later, in its own process (here — a
        thread); what the task had when the service was asked for is kept for the test."""
        seen = []

        def start(_runner, iid):
            t = store.load_task(iid)
            seen.append(flow.halted(t))
            th = __import__("threading").Timer(delay, flow.run, (iid,))
            th.start()
            self.addCleanup(th.join)
        p = mock.patch.object(flow, "service_start", start)
        p.start()
        self.addCleanup(p.stop)
        return seen

    def test_retry_waits_for_the_service(self):
        """Н-40: «Проверить снова» of a stuck node waits for the service like add — the answer is the end of THIS try
        (the rollback done, unenroll, «не поставилась», nothing left), not the previous «stuck» shown at once."""
        self.nw.set_scenario(apply="die", rollback="left")
        rc, out, err = self.cli(*self.add_argv("--foreground"), stdin=nw.PASSWORD + "\n")
        nid = store.load()["nodes"][0]["id"]
        self.assertEqual(store.must(store.load(), nid)["state"], "stuck")
        self.nw.set_scenario(apply="die", rollback="ok", kept=["pkg:docker.io", "pkg:containerd"])
        seen = self.retry_service()
        rc, out, err = self.cli("gw", "exit-node", "retry", nid, "--json")
        self.assertEqual(seen, [False])                                 # the old halt cleared before the service
        doc = json.loads(out)
        self.assertEqual((doc["node"]["state"], doc["node"]["left"], doc["going"]), ("failed", [], False))
        self.assertEqual(rc, 1)                                         # the node does not work: as add says it
        # Н-41: what goInstaller kept by design after its rollback is said (not «left»)
        self.assertEqual(doc["node"]["kept"], ["pkg:docker.io", "pkg:containerd"])
        rc, out, err = self.cli("gw", "exit-node", "show", nid)
        self.assertIn(tr("gw_nodes.ui.kept_line", what="pkg:docker.io, pkg:containerd"), out)

    def test_retry_no_wait(self):
        self.nw.set_scenario(apply="die", rollback="left")
        self.cli(*self.add_argv("--foreground"), stdin=nw.PASSWORD + "\n")
        nid = store.load()["nodes"][0]["id"]
        # the fake systemd starts no service: the answer comes at once, the node is said as it is now
        rc, out, err = self.cli("gw", "exit-node", "retry", nid, "--no-wait", "--json")
        self.assertEqual(rc, 0, out + err)
        doc = json.loads(out)
        self.assertEqual((doc["ok"], doc["going"]), (True, True))
        rc, out, err = self.cli("gw", "exit-node", "retry", nid, "--no-wait")
        self.assertIn(tr("gw_nodes.ui.retry_going", node=nid), out)

    def test_kept_after_a_failed_installation(self):
        """Н-41: a failed installation rolled back by goInstaller itself, its W_LEFT kept in the record."""
        self.nw.set_scenario(apply="failed:profile:awg2", kept=["pkg:docker.io", "pkg:\x1b[31mrunc<b>"])
        rc, out, err = self.cli(*self.add_argv("--foreground", "--json"), stdin=nw.PASSWORD + "\n")
        n = json.loads(out)["node"]
        self.assertEqual((n["state"], n["left"], n["kept"]), ("failed", [], ["pkg:docker.io", "pkg: [31mrunc"]))
        rc, out, err = self.cli("gw", "exit-node", "list")
        self.assertIn(tr("gw_nodes.ui.kept_line", what="pkg:docker.io, pkg: [31mrunc"), out)

    def test_texts_of_the_cli(self):
        """Н-37, Н-38, Н-39: «уже добавлена» with a code; the key of the node in show without a dangling space; a
        port out of range said before the password; no button «Проверить снова» in the texts of the CLI."""
        rc, out, err = self.cli(*self.add_argv("--foreground"), stdin=nw.PASSWORD + "\n")
        nid = store.load()["nodes"][0]["id"]
        rc, out, err = self.cli("gw", "exit-node", "show", nid)
        self.assertIn(tr("gw_nodes.ui.fp", type="ssh-ed25519", fp=self.nw.fp), out)
        self.assertNotIn(" :", out)
        before = self.nw.calls_text()
        rc, out, err = self.cli("gw", "exit-node", "add", nw.HOST, "--product", "govless", "--gv-mode", "lite",
                                "--fingerprint", self.nw.fp, "--password-stdin", "--yes", "--accept-terms", "--json",
                                stdin=nw.PASSWORD + "\n")
        self.assertEqual((rc, json.loads(out)["data"]["code"]), (1, "E_NODE_PRESENT"))
        rc, out, err = self.cli("gw", "exit-node", "add", "192.0.2.20", "--product", "govless", "--gv-mode", "lite",
                                "--gv-panel-port", "22", "--fingerprint", self.nw.fp, "--password-stdin", "--yes",
                                "--accept-terms", "--json", stdin=nw.PASSWORD + "\n")
        d = json.loads(out)
        self.assertEqual((rc, d["data"]["code"], d["data"]["detail"]), (1, "E_KEY_FIELD_VALUE",
                                                                          {"path": "products[0].panel_port"}))
        self.assertIn("--gv-panel-port", out)
        self.assertEqual(self.nw.calls_text(), before)                  # no ssh for either refusal
        for lang in ("ru", "en"):
            with open(os.path.join(os.path.dirname(flow.__file__), "..", "..", "i18n", "catalog", lang,
                                   "gw_nodes.json"), encoding="utf-8") as f:
                text = f.read()
            for button in ("«Проверить снова»", "«Check again»", "“Check again”"):
                self.assertNotIn(button, text)

    def test_delete_asks_with_numbers(self):
        rc, out, err = self.cli(*self.add_argv("--foreground"), stdin=nw.PASSWORD + "\n")
        nid = store.load()["nodes"][0]["id"]
        with mock.patch.object(cli_nodes, "_tty", lambda: True):
            rc, out, err = self.cli("gw", "exit-node", "del", nid, stdin="4\n")
        self.assertEqual(rc, 0)
        self.assertIn(" 1) ", err)
        self.assertIn(" 3) " + tr("gw_nodes.ui.del_purge"), err)          # U2: «Удалить всё с ноды» — Kaskad ставил
        self.assertIn(" 4) " + tr("gw_nodes.ui.cancel"), err)
        self.assertEqual(len(store.load()["nodes"]), 1)               # cancelled
        with mock.patch.object(cli_nodes, "_tty", lambda: True), mock.patch("kaskad.gw.ops.exit_del") as dl:
            rc, out, err = self.cli("gw", "exit-node", "del", nid, stdin="1\n")
        self.assertEqual((rc, dl.call_count), (0, 1))
        self.assertEqual(store.load()["nodes"], [])
        self.nw.fire_timers()
        self.assertEqual(self.nw.leftovers(), [])

    # ── U2 (NODE-U1): выдать и удалить выход, «Удалить всё с ноды» ──
    def ready_node(self, **gi):
        rc, out, err = self.cli(*self.add_argv("--foreground"), stdin=nw.PASSWORD + "\n")
        self.assertEqual(rc, 0, out + err)
        self.nw.goinstall(**gi)
        return store.load()["nodes"][0]

    def test_exit_add_and_del(self):
        n = self.ready_node(extra_addrs=["192.0.2.20"])
        rc, out, err = self.cli("gw", "exit-node", "exit-add", n["id"], "--json")      # no terminal: the flag is named
        self.assertNotEqual(rc, 0)
        self.assertIn("--addr", out)
        rc, doc, err = self.run_json("gw", "exit-node", "exit-add", n["id"], "--addr", "192.0.2.20")
        self.assertEqual(rc, 0, doc)
        self.assertEqual((doc["exit"]["addr"], doc["existed"]), ("192.0.2.20", False))
        rc, out, err = self.cli("gw", "exit-node", "list")
        self.assertIn("192.0.2.20", out)
        for t, _g in self.nw.hooks.added:
            self.assertNotIn(t, json.dumps(doc) + out + err + self.log())
        with mock.patch("kaskad.gw.ops.exit_del"):
            rc, doc, err = self.run_json("gw", "exit-node", "exit-del", n["id"], doc["exit"]["name"], "--yes")
        self.assertEqual((rc, doc["on_node"]), (0, "removed"))
        # the node does not answer: in a terminal — asked «только из Kaskad?», the answer «Да»
        self.nw.set_plan({"user-del": {"before": 99}})
        with mock.patch.object(cli_nodes, "_tty", lambda: True), mock.patch("kaskad.gw.ops.exit_del") as dl:
            rc, out, err = self.cli("gw", "exit-node", "exit-del", n["id"], "1", "--yes", stdin="1\n")
        self.assertEqual((rc, dl.call_count), (0, 1), out + err)
        self.assertIn(tr("gw_nodes.ui.exit_deleted_local", name=n["exits"][0]["name"]), out)
        self.assertEqual(store.load()["nodes"][0]["exits"], [])

    def test_exit_add_with_a_profile(self):
        """Н-92: ``--profile`` — the exit of that profile of goAmnezia Pro, named by it; a profile off at the node — the
        product's refusal by its words; in a terminal with two profiles known — asked which."""
        # owner 17.11: the node is installed with awg3 (3.1) — the exits of the installation are of awg3
        n = self.ready_node(extra_addrs=["192.0.2.20"], profiles=["awg3", "awg2"])
        self.assertEqual(set(e["name"].split("-")[2] for e in n["exits"]), {"awg3"})
        rc, doc, err = self.run_json("gw", "exit-node", "exit-add", n["id"], "--addr", "192.0.2.20", "--profile", "awg2")
        self.assertEqual(rc, 0, doc)
        self.assertEqual((doc["exit"]["profile"], doc["exit"]["name"].split("-")[2]), ("awg2", "awg2"))
        rc, out, err = self.cli("gw", "exit-node", "exit-add", n["id"], "--addr", "192.0.2.20", "--profile", "awg1")
        self.assertNotEqual(rc, 0)
        self.assertIn("Профиль awg1 у goAmnezia Pro на ноде выключен", out + err)
        with mock.patch.object(cli_nodes, "_tty", lambda: True):             # 3.1 and 2.0 known: «Какой профиль?»
            rc, out, err = self.cli("gw", "exit-node", "exit-add", n["id"], stdin="1\n3\n")
        self.assertEqual(rc, 0, out + err)
        self.assertIn(tr("gw_nodes.ui.exit_profile_q"), out + err)
        self.assertEqual(store.load()["nodes"][0]["exits"][-1]["name"].split("-")[2], "awg3")

    def test_del_purge(self):
        n = self.ready_node(kept=["pkg:docker.io", "pkg:nginx", "img:amnezia-awg2", "image:amneziavpn/amneziawg-go"])
        # Н-122: the image the product built goes with it; one a container still uses stays and is named with the cause
        self.nw.docker({"amnezia-awg2": {"tags": ["latest"]}, "postgres": {"tags": ["16"]},
                        "amneziavpn/amneziawg-go": {"tags": ["1.0"], "used": True}})
        rc, out, err = self.cli("gw", "exit-node", "del", n["id"], "--purge", "--keep-exits", "--yes")
        self.assertNotEqual(rc, 0)
        with mock.patch("kaskad.gw.ops.exit_del") as dl, mock.patch.object(cli_nodes, "_r", lambda: None):
            rc, out, err = self.cli("gw", "exit-node", "del", n["id"], "--purge", "--yes")     # no runner: inline
        self.assertEqual((rc, dl.call_count), (0, 1), out + err)
        self.assertIn(tr("gw_nodes.ui.purged", node=n["id"], n=1), out)
        # Н-78: what went and what stayed on the node — said, not «всё удалено»
        self.assertIn("удалено: goAmnezia Pro со всеми пользователями, пользователь kaskad и посредник goKaskad K-3.", out)
        self.assertIn("удалите сами, если не нужно: пакеты docker.io, nginx.\n", out)       # REV-RC-33721 N2: the tried
        self.assertIn("\nОбразы Docker этой установки goKaskad K-3 удалить не смог — удалите сами, если не нужны: "  # image — a
                      "amneziavpn/amneziawg-go (заняты контейнером на ноде).", out)              # line of its own
        self.assertEqual(sorted(self.nw.docker_images()), ["amneziavpn/amneziawg-go", "postgres"])    # not ours: intact
        self.assertNotIn("всё удалено", out)
        self.assertEqual(store.load()["nodes"], [])
        self.nw.fire_timers()
        self.assertEqual(self.nw.leftovers(), [])

    def test_service_did_not_start(self):
        """systemd refuses the unit: the node is ready for Ш6, said so; «Проверить снова» starts the service."""
        self.w.sysd.fail["enable"] = "Failed to enable unit"
        rc, out, err = self.cli(*self.add_argv("--no-wait", "--json"), stdin=nw.PASSWORD + "\n")
        self.assertNotEqual(rc, 0)
        self.assertEqual(json.loads(out)["data"]["code"], "E_SERVICE")
        n = store.load()["nodes"][0]
        self.assertEqual((n["state"], n["code"], n["enrolled"]), ("check_again", "E_SERVICE", True))
        self.assertEqual(store.load_task(n["iid"])["step"], "transfer")
        del self.w.sysd.fail["enable"]
        flow.retry(n["id"], runner=self.w.runner)
        self.assertTrue(self.w.sysd.units[flow.UNIT % n["iid"]]["enabled"])
        rc, out, err = self.cli("gw", "exit-node", "run", n["iid"])
        self.assertEqual(store.must(store.load(), n["id"])["state"], "ready")
