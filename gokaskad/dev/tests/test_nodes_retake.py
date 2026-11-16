"""NODE-RETAKE (owner 13.11): a node enrolled by a Kaskad that was reinstalled later could not be added in the new one —
«Не удалось настроить управление нодой (user_exists); на ноде всё убрано. E_SETUP_FAILED», a dead end. The whole
``add`` offline (tests/nodes_world.py): the probe says who holds the node (fixed words only), the person is asked
«Забрать её?» before the choice, the consent goes into the record and the journal, the setup swaps the management
(«Взять выходы» goes on as before); «Отмена» — nothing on the node changes; a user kaskad Kaskad did not make — refused
before any question; a failed take-over puts the management of the Kaskad before back."""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import json
import os
import re
import shutil
import unittest
from unittest import mock

from kaskad.errors import USAGE, KaskadError
from kaskad.gw.nodes import flow, scripts, sshc, store
from kaskad.i18n import has, tr, use_lang
from tests import jsparts
from tests import nodes_world as nw
from tests.test_nodes_flow import FlowCase
from tests.test_r14_nodes_ui import i18n, read, run_node

MGMT = ("/etc/kaskad-node/node.json", "/etc/kaskad-node/policy.json", "/usr/local/sbin/kaskad-node",
        "/etc/sudoers.d/kaskad-node", "/home/kaskad/.ssh/authorized_keys", "/etc/passwd", "/etc/shadow")


class FlagUi(object):
    """nw.ui that also keeps the flag of each question (the CLI's way to answer it)."""

    def __init__(self, answers=None):
        self.ui = nw.ui(answers)
        self.flags = []
        real = self.ui.choose

        def choose(question, options, default=1, flag=None):
            self.flags.append(flag)
            return real(question, options, default, flag)
        self.ui.choose = choose


class RetakeCase(FlowCase):

    def setUp(self):
        super().setUp()
        self.first = self.base + "/g"

    def old_gateway(self, product=True):
        """A Kaskad enrolled the node (goAmnezia Pro on it, goInstaller 1.3.2), then it was reinstalled: this gateway
        knows nothing of the node (a new KASKAD_ROOT), the node keeps the management of the old one."""
        res, _ui = self.add(families=[4])
        if product:
            self.w.goinstall()
        old = json.loads(self.read("/etc/kaskad-node/node.json"))["nid"]
        env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base + "/g2"})
        env.start()
        self.addCleanup(env.stop)
        self.assertEqual(store.load()["nodes"], [])
        return old

    def read(self, p):
        with open(self.w.R + p, "rb") as f:
            return f.read()

    def mgmt(self):
        out = {}
        for p in MGMT:
            try:
                out[p] = (self.read(p), os.stat(self.w.R + p).st_mode & 0o7777)
            except OSError:
                out[p] = None
        return out

    def journal(self):
        from kaskad import paths
        try:
            with open(paths.log(), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""


class TakeOver(RetakeCase):

    def test_the_owner_case_take_it_and_its_exits(self):
        """The node of a reinstalled Kaskad: one question «Забрать её?» (flag --retake) before «Взять выходы», then
        the same path as any node with a product: its exits in the pool. On the node — node.json of this gateway, only
        its key for kaskad (the old line gone), no copy of the old management (committed after the sign-in)."""
        old = self.old_gateway()
        f = FlagUi()
        res, ui = self.add(ui=f.ui, families=[4], take=True)
        self.assertEqual(f.flags[:2], ["--fingerprint", "--retake"])
        self.assertEqual(ui.asked[1], tr("gw_nodes.ui.retake_q"))
        n = self.node(res["node"])
        self.assertTrue(res["taken"])
        self.assertEqual((n["state"], n["enrolled"]), ("ready", True))
        self.assertEqual(len(n["exits"]), 1)
        self.assertEqual(json.loads(self.read("/etc/kaskad-node/node.json"))["nid"], res["node"])
        ak = self.read("/home/kaskad/.ssh/authorized_keys").decode()
        self.assertNotIn(old, ak)
        self.assertEqual(ak.count("kaskad-node:"), 1)
        self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))
        self.assertNotIn("/root/.ssh/authorized_keys:kaskad-setup", self.w.leftovers())
        # the consent: who and when in the record, the journal says it (no secret)
        self.assertEqual(sorted(n["retake"]), ["at", "by", "was"])
        self.assertEqual((n["retake"]["by"], n["retake"]["was"]), ("cli", "other"))
        self.assertEqual(n["retake"]["at"], int(self.clock[0]))
        log = self.journal()
        self.assertIn("GW exit-node retake by=cli iid=%s node=%s was=other" % (res["iid"], res["node"]), log)
        self.assertIn("GW exit-node retaken iid=%s node=%s" % (res["iid"], res["node"]), log)
        self.assertNoSecrets(ui)

    def test_what_was_left_is_taken_the_same_way(self):
        """No node.json, the user kaskad of a Kaskad with its key (the owner's node after the failed tries): «was»
        «left» and the install path goes on."""
        old = self.old_gateway(product=False)
        os.unlink(self.w.R + "/etc/kaskad-node/node.json")
        res, ui = self.add(families=[4])
        n = self.node(res["node"])
        self.assertEqual((n["state"], n["retake"]["was"]), ("ready", "left"))
        self.assertEqual(ui.asked[1], tr("gw_nodes.ui.retake_left_q"))    # nit 2: «осталась от прежнего Kaskad»
        self.assertNotEqual(tr("gw_nodes.ui.retake_left_q"), tr("gw_nodes.ui.retake_q"))
        self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))       # committed right after Ш5
        self.assertNotIn(old, self.read("/home/kaskad/.ssh/authorized_keys").decode())

    def test_the_flag_answers_the_question(self):
        """--retake (opts ``retake``) — the consent given before: no question; the CLI without a terminal and
        without the flag — a refusal naming it (CliUi)."""
        self.old_gateway()
        f = FlagUi()
        res, ui = self.add(ui=f.ui, families=[4], take=True, retake=True)
        self.assertNotIn("--retake", f.flags)
        self.assertEqual(self.node(res["node"])["retake"]["by"], "cli")
        # --retake on a node nobody holds: nothing is taken over (no record of a consent, no commit)
        env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base + "/g3"})
        env.start()
        self.addCleanup(env.stop)
        with mock.patch.object(flow, "who", lambda out: {"node": "none", "nid": None, "user": "none"}), \
                mock.patch.object(flow, "_setup", wraps=flow._setup) as setup, self.assertRaises(flow.NodeError):
            self.add(families=[4], take=True, retake=True)
        self.assertIs(setup.call_args.kwargs["take"], False)
        from kaskad.gw import cli_nodes
        with mock.patch.object(cli_nodes, "_tty", lambda: False), self.assertRaises(KaskadError) as c:
            cli_nodes.CliUi(mock.Mock(json=False)).choose(tr("gw_nodes.ui.retake_q"), ["a", "b"], flag="--retake")
        self.assertIn("--retake", str(c.exception))

    def test_cancel_leaves_the_node_as_it_was(self):
        self.old_gateway()
        before = self.mgmt()
        with self.assertRaises(KaskadError) as c:
            self.add(ui=nw.ui([1, 2]), families=[4], take=True)
        self.assertEqual(c.exception.code, USAGE)
        self.assertEqual(self.mgmt(), before)
        self.assertEqual(store.load()["nodes"], [])                       # no record left
        self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))
        self.assertNotIn("GW exit-node retake ", self.journal())

    def test_failed_sign_in_puts_the_old_management_back(self):
        """The setup went through, the gateway could not sign in as kaskad: undo puts every file of the Kaskad
        before back (its key, node.json, sudoers, the mediator); the user stays as he was."""
        self.old_gateway()
        before = self.mgmt()
        real = flow.agent_call

        def call(sess, action, *a, **kw):
            if action == "version":
                raise sshc.SshError("E_SSH_AUTH")
            return real(sess, action, *a, **kw)
        with mock.patch.object(flow, "agent_call", call), self.assertRaises(flow.NodeError) as c:
            self.add(families=[4], take=True)
        self.assertEqual((c.exception.ncode, c.exception.detail), ("E_SETUP_FAILED", {"step": "kaskad_e_ssh_auth"}))
        self.assertEqual(self.mgmt(), before)
        self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))
        with use_lang("ru"):
            self.assertEqual(flow.text("E_SETUP_FAILED", c.exception.detail),
                             tr("gw_nodes.code.E_SETUP_FAILED.kaskad_ssh"))

    def test_a_failed_take_puts_the_old_management_back(self):
        """REV-NODE-RETAKE S2: «Взять выходы» fails (not E_EXIT_ADD) — the commit came before it, so the undo went by
        node.json: the management of the Kaskad before removed and the user kaskad (not made by this run) deleted.
        Now the commit is the last step: the management before is back byte for byte, the user as he was."""
        self.old_gateway()
        before = self.mgmt()
        from kaskad.gw.nodes import manage

        def boom(*a, **kw):
            raise flow.NodeError("E_RESULT_INVALID")
        with mock.patch.object(manage, "take", boom), self.assertRaises(flow.NodeError) as c:
            self.add(families=[4], take=True)
        self.assertEqual(c.exception.ncode, "E_RESULT_INVALID")
        self.assertEqual(self.mgmt(), before)
        self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))
        self.assertNotIn("GW exit-node retaken", self.journal())

    def test_a_lost_commit_answer_keeps_the_take_over(self):
        """S2: the commit removed PREV and its answer was lost (or it could not remove it): nothing is undone — the
        undo by node.json would wipe the node and delete a user this run did not make, under the words «всё вернули
        как было». The node is this gateway's (its key kept), the journal says the commit was not answered."""
        self.old_gateway()
        for how in ("lost", "kept"):
            with self.subTest(how=how):
                env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base + "/g-" + how})
                env.start()
                self.addCleanup(env.stop)
                users = (self.read("/etc/passwd"), self.read("/etc/shadow"))
                real = scripts.commit
                cut = ('[ "$BY" = "$NID" ] && {', 'rm -rf "$B"; exit 0; {') if how == "lost" else \
                    ('rm -rf "$B" ||', "false ||")
                with mock.patch.object(scripts, "commit", lambda nid: real(nid).replace(*cut)):
                    res, ui = self.add(families=[4], take=True)
                n = self.node(res["node"])
                self.assertEqual((res["taken"], n["state"], n["enrolled"]), (True, "ready", True))
                self.assertEqual(json.loads(self.read("/etc/kaskad-node/node.json"))["nid"], res["node"])
                self.assertEqual(self.read("/home/kaskad/.ssh/authorized_keys").decode().count("kaskad-node:"), 1)
                self.assertIn("kaskad-node:" + res["node"], self.read("/home/kaskad/.ssh/authorized_keys").decode())
                self.assertEqual((self.read("/etc/passwd"), self.read("/etc/shadow")), users)    # the user kept
                self.assertTrue(os.path.exists(os.path.join(store.node_dir(res["node"]), "key")))
                self.assertEqual(os.path.lexists(self.w.R + scripts.PREV), how == "kept")
                # a warning code of its own: the take-over holds (E_SETUP_FAILED read as a failure in the journal)
                self.assertIn("GW exit-node retaken code=W_RETAKE_UNCONFIRMED iid=%s node=%s step=retake"
                              % (res["iid"], res["node"]), self.journal())
                self.assertNotIn("retaken code=E_", self.journal())
                self.assertFalse(any("как было" in x or "as it was" in x for x in ui.said))
                with open(self.w.R + "/etc/kaskad-node/node.json", "w") as f:     # the next try: held again
                    f.write('{"nid":"n-ffffffff"}\n')

    def test_the_commit_is_the_last_step(self):
        """S2: the commit goes after «Взять выходы» (its E_EXIT_ADD too: the node stays, its exits that went in) and
        right after Ш5 of an installation; a failure after it is not undone (``commit_sent``): no wipe, the key kept."""
        from kaskad.gw.nodes import manage
        self.old_gateway()
        order = []
        real_take, real_commit = manage.take, scripts.commit

        def take(*a, **kw):
            order.append("take")
            raise flow.NodeError("E_EXIT_ADD", {"name": "x"})

        def commit(nid):
            order.append("commit")
            return real_commit(nid)
        with mock.patch.object(manage, "take", take), mock.patch.object(scripts, "commit", commit):
            res, _ui = self.add(families=[4], take=True)
        self.assertEqual(order, ["take", "commit"])
        self.assertEqual(self.node(res["node"])["state"], "exit_add_failed")
        self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))
        self.assertRegex(self.journal(), r"(?m)GW exit-node retaken iid=%s node=%s\s*$" % (res["iid"], res["node"]))
        real_update = store.update_node
        # «Взять выходы» went, a failure after the commit while root is still open: no undo (it went by node.json:
        # the management and the user of the Kaskad before gone), the key kept; then the installation path (what a
        # Kaskad left): committed right after Ш5, a failure after that — the same
        for case, state in (("take", "legs"), ("install", "transfer")):
            with self.subTest(case=case):
                env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base + "/g-" + case})
                env.start()
                self.addCleanup(env.stop)
                if case == "install":
                    self.w.goinstall(installed={})
                    os.unlink(self.w.R + "/etc/kaskad-node/node.json")
                users = (self.read("/etc/passwd"), self.read("/etc/shadow"))

                def update(nid, **kw):
                    if kw.get("state") == state:
                        raise RuntimeError("the gateway's disk")
                    return real_update(nid, **kw)
                with mock.patch.object(store, "update_node", update), self.assertRaises(RuntimeError):
                    self.add(families=[4], take=case == "take")
                nid = store.load()["nodes"][0]["id"]
                self.assertEqual(json.loads(self.read("/etc/kaskad-node/node.json"))["nid"], nid)
                self.assertEqual((self.read("/etc/passwd"), self.read("/etc/shadow")), users)
                self.assertIn("kaskad-node:" + nid, self.read("/home/kaskad/.ssh/authorized_keys").decode())
                self.assertTrue(os.path.exists(os.path.join(store.node_dir(nid), "key")))
                self.assertFalse(os.path.lexists(self.w.R + scripts.PREV))


class Refused(RetakeCase):

    def test_a_foreign_user_kaskad_before_any_question(self):
        """A user kaskad Kaskad did not make (another shell): refused right after the probe, no question, the node
        untouched; the words say it plainly, the code stays E_SETUP_FAILED."""
        self.w.kaskad_user(shell="/bin/bash", ak=["ssh-ed25519 AAAAmine me@laptop"])
        before = self.mgmt()
        f = FlagUi()
        with self.assertRaises(flow.NodeError) as c:
            self.add(ui=f.ui, families=[4], retake=True)
        self.assertEqual((c.exception.ncode, c.exception.detail), ("E_SETUP_FAILED", {"step": "user_foreign"}))
        self.assertEqual(f.flags, ["--fingerprint"])
        self.assertEqual(self.mgmt(), before)
        with use_lang("ru"):
            self.assertEqual(str(c.exception), "На ноде выхода уже есть пользователь kaskad, созданный не goKaskad K-3 — нода не "
                                               "тронута.")
        with use_lang("en"):
            self.assertTrue(flow.text("E_SETUP_FAILED", c.exception.detail).startswith(
                "The exit node already has a user kaskad"))
        self.assertEqual(store.load()["nodes"][0]["state"], "refused")     # nit 5: nothing changed — a refusal

    def test_a_node_of_this_gateway_under_another_address(self):
        """node.json of a node this gateway has (added by its IP, now by a name): «уже добавлена», not «другой
        Kaskad» — a take-over of itself would cut its own record off."""
        res, _ui = self.add(families=[4])
        with open(self.w.world) as f:
            w = json.load(f)
        w["host"] = "192.0.2.11"                                         # the same node, reached by its second address
        with open(self.w.world, "w") as f:
            json.dump(w, f)
        with self.assertRaises(flow.NodeError) as c:
            self.add(families=[4], host="192.0.2.11")
        self.assertEqual((c.exception.ncode, c.exception.detail["node"]), ("E_NODE_PRESENT", res["node"]))
        self.assertEqual(json.loads(self.read("/etc/kaskad-node/node.json"))["nid"], res["node"])
        with use_lang("ru"):                                             # nit 4: its own words, not «второй продукт»
            # backlog 3.3.7.24: named as the panel names it (its name, else its address), not by its id
            self.assertEqual(flow.text("E_NODE_PRESENT", c.exception.detail), "Эта нода выхода уже есть в этом goKaskad K-3 — «%s». Нода не "
                             "тронута; чтобы добавить её заново, сначала удалите ту ноду." % nw.HOST)
        with use_lang("en"):
            self.assertIn("in this goKaskad K-3 — “%s”." % nw.HOST, flow.text("E_NODE_PRESENT", c.exception.detail))
            self.assertNotIn(res["node"], flow.text("E_NODE_PRESENT", c.exception.detail))
        # review 3.3.7.24 (1): the CLI's words (the exception's) say which node to delete — by its id, the NODE of
        # «exit-node del»; the panel's (flow.text by the code and the detail) stay without the command
        self.assertIn("kaskadctl gw exit-node del %s." % res["node"], str(c.exception))
        self.assertIn(nw.HOST, str(c.exception))
        for lang in ("ru", "en"):
            with use_lang(lang):
                self.assertNotIn("exit-node del", flow.text("E_NODE_PRESENT", c.exception.detail))
        self.assertEqual([n["id"] for n in store.load()["nodes"]], [res["node"]])     # no second record

    def test_the_setup_refuses_when_the_probe_said_nothing(self):
        """The probe's line missing (or a word off the list): no question — the setup itself refuses another
        gateway's node without the flag, and the node is untouched (the words: «подключена к другому Kaskad»)."""
        self.old_gateway()
        before = self.mgmt()
        with mock.patch.object(flow, "who", lambda out: {"node": "none", "nid": None, "user": "none"}), \
                self.assertRaises(flow.NodeError) as c:
            self.add(families=[4], take=True)
        self.assertEqual(c.exception.detail, {"step": "other_gateway"})
        self.assertEqual(self.mgmt(), before)
        self.assertEqual(store.load()["nodes"][0]["state"], "refused")     # nit 5: not «failed» (no «Повторить»)
        with use_lang("en"):
            self.assertTrue(flow.text("E_SETUP_FAILED", c.exception.detail).startswith(
                "This exit node is connected to another goKaskad K-3."))


class WhoLine(RetakeCase):
    """Only the fixed words of the probe's line are taken: a hostile node can make the question appear or not, never
    put its words anywhere (the setup decides on the node by the same rule)."""

    def test_parse(self):
        ok = b"x\nKASKAD-WHO here n-0a1b2c3d left\n{}\n"
        self.assertEqual(flow.who(ok), {"node": "here", "nid": "n-0a1b2c3d", "user": "left"})
        self.assertEqual(flow.who(b"KASKAD-WHO none - foreign"), {"node": "none", "nid": None, "user": "foreign"})
        for bad in (b"", b"KASKAD-WHO here n-0a1b2c3d left; rm -rf /", b"KASKAD-WHO maybe - left",
                    b"KASKAD-WHO here n-0A1B2C3D left", b"KASKAD-WHO here <b>x</b> left", b"\xff\xfe",
                    b"KASKAD-WHO  here n-0a1b2c3d left x"):
            self.assertEqual(flow.who(bad), {"node": "none", "nid": None, "user": "none"}, bad)

    def test_texts_of_every_step_of_the_setup(self):
        """Every refusal and failure the setup script can say has its own words in both languages (no raw step in
        brackets), the refusals say «не тронута»; the gateway's own steps too."""
        import re
        text = scripts.setup("n-0123abcd", "0123456789abcdef", nw.PUBKEY, b"x", "SHA256:" + "A" * 43, 1)
        steps = set(re.findall(r"\bdie ([a-z_]+)", text)) - {"no_"}
        cmds = re.search(r"for c in ([a-z0-9 ]+); do", text).group(1).split()
        self.assertGreater(len(steps), 15)
        for lang in ("ru", "en"):
            with use_lang(lang):
                for st in sorted(steps) + ["no_" + c for c in cmds] + ["keygen", "answer", "setup", "kaskad_e_ssh_auth",
                                                                       "kaskad_version", "tail"]:
                    key = "no_cmd" if st.startswith("no_") else "kaskad_ssh" if st == "kaskad_e_ssh_auth" else st
                    self.assertTrue(has("gw_nodes.code.E_SETUP_FAILED." + key), (lang, st))
                    self.assertEqual(flow.text("E_SETUP_FAILED", {"step": st}),
                                     tr("gw_nodes.code.E_SETUP_FAILED." + key, cmd=st[3:]), (lang, st))
                for st in ("other_gateway", "user_exists", "user_foreign", "not_root", "no_visudo", "who"):
                    self.assertIn("не тронута" if lang == "ru" else "untouched", flow.text("E_SETUP_FAILED", {"step": st}))
                # nit 5: a step whose words say «не тронута» is a refusal (the record «refused»), any other — «failed»
                for st in sorted(steps) + ["no_" + c for c in cmds] + ["kaskad_version", "tail", "keygen"]:
                    untouched = ("не тронута" if lang == "ru" else "untouched") in flow.text("E_SETUP_FAILED", {"step": st})
                    self.assertEqual(flow.refusal("E_SETUP_FAILED", {"step": st}), untouched, (lang, st))
                self.assertIn("visudo", flow.text("E_SETUP_FAILED", {"step": "no_visudo"}))
                # a step of the node's own (not ours) — the general words, the step cleaned
                self.assertIn("x y", flow.text("E_SETUP_FAILED", {"step": "x\ny"}))


@unittest.skipUnless(shutil.which("node"), "no node")
class WindowTest(unittest.TestCase):
    """The step «retake» of the window (pages/nodes.js, panel and wizard): the real step1 in node, the components
    stubbed — the address and key rows, the question as a warning (the panel's U.al), «Отмена» answers 2 and «Забрать
    ноду» answers 1 at the step «retake»; the window stays at its step 1 «Подключение»."""

    def test_the_question_and_its_two_buttons(self):
        src = read("pages/nodes.js")
        c = lambda n: jsparts.const(src, n)
        f = lambda n: jsparts.function(src, n)
        out = run_node("""
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const H = { isPhone: () => false, icon: () => 0 };
const U = { btn: (l, kind, fn) => ({ btn: l, kind, fn }), kv: (rows) => ({ kv: rows.filter(Boolean).map((r) => [r.k, r.v]) }),
  al: (tone, a, b, o) => ({ al: [tone, a, b, (o || {}).role || null] }), p: (x) => ({ p: x }), code: (x) => ({ code: x }),
  input: () => ({}), field: () => ({}), radio: () => ({}) };
const el = (tag, a, ...kids) => ({ tag, a, kids });
const lab = (x) => ({ lab: x }), busyLine = (x) => ({ busy: x });
const answered = [];
const answer = (W, step, v) => answered.push([step, v]);
const change = () => {}, start = () => {}, password = () => {}, cancelOther = () => {}, draw = () => {};
""" + "\n".join([c("FINAL"), c("lastLine"), c("codeOf"), c("refusal"), c("hostOf"), c("keyType"), c("fpBody"),
                 c("fpGroups"), c("fpShort"), c("stepOf"), f("step1")]) + """
const W = { st: { step: "retake", phase: "login", waiting: true, fp: "SHA256:" + "A".repeat(43), host: "192.0.2.10", port: 22,
  auth: "password", lines: [] }, host: "192.0.2.10", d: { close() {} }, err: "" };
const body = [];
const foot = step1(W, body);
const n = stepOf(W);
foot.forEach((b) => b.fn());
W.err = "not now";
const body2 = [];
step1(W, body2);
W.err = ""; W.st.was = "left";
const body3 = [];
step1(W, body3);
console.log(JSON.stringify({ body, foot: foot.map((b) => [b.btn, b.kind]), answered, n, err: body2[body2.length - 1],
  left: body3[1] }));
""")
        self.assertEqual(out["n"], 1)
        self.assertEqual(out["body"][0]["kv"], [["nw.addr", "192.0.2.10"], ["nw.keyOf", "SHA256:AAAA…AAA"]])
        self.assertEqual(out["body"][1]["al"], ["warning", "nw.retakeQ", "nw.retakeText", "alert"])
        self.assertEqual(out["foot"], [["c.cancel", "tertiary"], ["nw.retakeYes", "primary"]])
        self.assertEqual(out["answered"], [["retake", 2], ["retake", 1]])
        self.assertEqual(out["err"]["al"], ["danger", "not now", "", None])
        self.assertEqual(out["left"]["al"], ["warning", "nw.retakeLeftQ", "nw.retakeLeftText", "alert"])   # nit 2
        ru, en = i18n("pages/nodes-i18n-ru.js"), i18n("pages/nodes-i18n-en.js")
        self.assertEqual((ru["nw.retakeQ"] + " " + ru["nw.retakeText"], ru["nw.retakeYes"]),
                         ("Эта нода выхода уже подключена к другому goKaskad K-3. Забрать её? Прежний goKaskad K-3 потеряет управление "
                          "нодой; установленные на ней продукты и их выходы останутся.", "Забрать ноду"))
        for k in ("nw.retakeQ", "nw.retakeText", "nw.retakeYes", "nw.retakeLeftQ", "nw.retakeLeftText"):
            self.assertTrue(en[k] and not re.search("[а-яё]", en[k], re.I), k)
        # the server says the same words to the CLI (the window draws its own keys)
        with use_lang("ru"):
            self.assertEqual(tr("gw_nodes.ui.retake_q"), ru["nw.retakeQ"] + " " + ru["nw.retakeText"])
            self.assertEqual(tr("gw_nodes.ui.retake_yes"), ru["nw.retakeYes"])
            self.assertEqual(tr("gw_nodes.ui.retake_left_q"), ru["nw.retakeLeftQ"] + " " + ru["nw.retakeLeftText"])
            self.assertEqual(ru["nw.retakeLeftQ"], "Эта нода выхода осталась от прежнего goKaskad K-3. Забрать её?")
        with use_lang("en"):
            self.assertEqual(tr("gw_nodes.ui.retake_q"), en["nw.retakeQ"] + " " + en["nw.retakeText"])
            self.assertEqual(tr("gw_nodes.ui.retake_yes"), en["nw.retakeYes"])
            self.assertEqual(tr("gw_nodes.ui.retake_left_q"), en["nw.retakeLeftQ"] + " " + en["nw.retakeLeftText"])

    def test_the_dev_mock_has_the_scene(self):
        src = read("dev-mock-nodes.js")
        self.assertIn("scene === 'retake'", src)
        self.assertIn("b.step === 'retake'", src)
