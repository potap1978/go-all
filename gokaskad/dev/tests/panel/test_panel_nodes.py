"""NODE-W1 (SPEC-exit-node-web-manual-2026-11-12, W3 и W5): окно «Добавить ноду выхода» через API панели на мире
tests/nodes_world.py — настоящая панель (PanelCase), настоящий отдельный процесс сессии (tests/fixtures/nodes/
web_child.py → web.session_main), заглушки ноды и GitHub. Удача паролем и ключом; пароль до «Совпадает» сервер
отвергает (и панель, и сам процесс); отмена на каждом шаге и во время работы — записи нет, на ноде ничего; две сессии;
просроченная; чужой id; пароль не найден в журналах, состоянии, /etc/kaskad, /run/kaskad, argv и окружении процесса."""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from kaskad.gw.nodes import flow, store, web
from kaskad.i18n import tr
from kaskad.panel import nodes as pnodes
from tests import nodes_world as nw
from tests.panel.panelcase import PanelCase
from tests.test_nodes_flow import _short_tmp

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHILD = os.path.join(HERE, "fixtures", "nodes", "web_child.py")
WHAT = {"products": ["goamnezia"], "ga_mode": "lite", "families": [4], "accept_terms": True}


class NodesWebCase(PanelCase):

    def setUp(self):
        super().setUp()
        base = _short_tmp()
        self.addCleanup(shutil.rmtree, base, True)
        self.base = self.tmp = base         # tmp: a mixin's own «base» (the wizard's path, NODE-WZ) does not hide it
        self.nw = nw.NodeWorld(base + "/w")
        for p in self.nw.patches():
            p.start()
            self.addCleanup(p.stop)
        self.service = base + "/service.jsonl"
        self.cfg = {"path": list(sys.path), "world": self.nw.base, "service": self.service, "idle": None}
        self.procs, self.launched, self.seen = [], [], []
        p = mock.patch.object(web, "LAUNCH", self.launch)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.reap)

    def launch(self, runner, lang):
        path = os.path.join(self.tmp, "child-%d.json" % len(self.procs))
        with open(path, "w") as f:
            json.dump(self.cfg, f)
        argv = [sys.executable, CHILD, path]
        env = dict(os.environ)
        self.launched.append((argv, env))
        err = open(os.path.join(self.tmp, "child-%d.err" % len(self.procs)), "w")
        self.addCleanup(err.close)
        self.procs.append(subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=err, stderr=err))

    def reap(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()

    # ── the API of the window ──
    def post(self, path, body, status=200):
        r = self.call("POST", path, body)
        self.seen.append(r.text)
        self.assertEqual(r.status, status, r)
        return r.json()

    def start(self, auth="password"):
        doc = self.post("/api/gw/nodes/add", {"host": nw.HOST, "port": 22, "auth": auth})
        self.assertRegex(doc["sid"], r"\A[0-9a-f]{64}\Z")
        return doc["sid"]

    def state(self, sid, status=200):
        return self.post("/api/gw/nodes/add/state", {"sid": sid}, status)

    def wait_step(self, sid, step, timeout=30.0):
        end = time.time() + timeout
        while True:
            st = self.state(sid)["state"]
            if st["step"] == step or st["step"] in web.FINAL or time.time() > end:
                self.assertEqual(st["step"], step, (st, self.child_err()))
                return st
            time.sleep(0.05)

    def child_err(self):
        out = ""
        for f in sorted(glob.glob(os.path.join(self.tmp, "child-*.err"))):
            with open(f) as fh:
                out += fh.read()[-3000:]
        return out

    def answer(self, sid, step, value, status=200):
        return self.post("/api/gw/nodes/add/answer", {"sid": sid, "step": step, "value": value}, status)

    def password(self, sid, pw=nw.PASSWORD, status=200):
        r = self.call("POST", "/api/gw/nodes/add/password", raw_body=(sid + "\n" + pw).encode("utf-8"),
                      headers={"Content-Type": "text/plain; charset=utf-8"})
        self.seen.append(r.text)
        self.assertEqual(r.status, status, r)
        return r.json()

    def to_what(self, sid):
        st = self.wait_step(sid, "fp")
        self.assertEqual((st["fp"], st["waiting"]), (self.nw.fp, True))
        self.answer(sid, "fp", 1)
        self.wait_step(sid, "password")
        self.password(sid)
        return self.wait_step(sid, "what")

    def nodes(self):
        doc = self.call("GET", "/api/gw/nodes").json()
        self.seen.append(json.dumps(doc))
        return doc

    def no_record(self):
        self.assertEqual(self.nodes()["nodes"], [])
        self.assertEqual(self.nw.leftovers(), [])
        self.assertEqual(store.tasks(), [])


class AddTest(NodesWebCase):

    def test_password_path_to_the_service_and_no_password_anywhere(self):
        sid = self.start()
        st = self.wait_step(sid, "fp")
        self.assertEqual(st["key_type"], "ssh-ed25519")
        self.assertNotIn("sid", st)
        # the password before «Совпадает»: the panel refuses it, and so does the session process itself
        with mock.patch.object(web, "send", wraps=web.send) as sent:
            doc = self.password(sid, status=409)
        self.assertEqual(doc["code"], "password_first")
        self.assertEqual(sent.call_count, 0)                                # the panel itself refused: nothing sent
        self.assertEqual(web.send({"op": "password", "sid": sid}, payload=nw.PASSWORD.encode())["code"], "not_now")
        self.assertNotIn("bash", self.nw.calls_text())                      # nothing signed in on the node yet
        bufs, real = [], pnodes._read_body

        def spy(req):
            buf, n = real(req)
            bufs.append(buf)
            return buf, n
        with mock.patch.object(pnodes, "_read_body", spy):
            st = self.to_what(sid)
        self.assertTrue(bufs)
        self.assertEqual([b for b in bufs if any(b)], [])                   # the buffer of the password — zeroed
        self.assertIn(nw.HOST, st["facts"]["v4"])
        self.assertEqual(st["phase"], "what")
        # while the session waits — argv and the environment of its process (the password went through already)
        pid = self.procs[0].pid
        ps = subprocess.run(["ps", "-ww", "-E" if sys.platform == "darwin" else "e", "-o", "command=", "-p", str(pid)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout
        self.assertIn("web_child.py", ps)
        self.assertNotIn(nw.PASSWORD, ps)
        for argv, env in self.launched:
            self.assertNotIn(nw.PASSWORD, json.dumps(argv) + json.dumps(env))
        self.answer(sid, "what", WHAT)
        st = self.wait_step(sid, "started")
        node = st["node"]
        with open(self.service) as f:
            self.assertEqual(json.loads(f.read())["iid"], st["iid"])         # the service of the node took over
        rows = self.nodes()["nodes"]
        self.assertEqual([(n["id"], n["state"]) for n in rows], [(node, "transfer")])
        self.assertEqual((rows[0]["ring"]["stage"], rows[0]["ring"]["error"]), (2, False))
        flow.run(st["iid"])                                                   # the service
        n = self.nodes()["nodes"][0]
        self.assertEqual((n["state"], n["step"], n["ring"]["stage"], n["ring"]["stage_part"]), ("ready", "done", 5, 1.0))
        self.assertEqual(len(n["exits"]), 1)
        self.assertIsNone(self.nodes()["add"])
        # the password: not in the state, the files of Kaskad, /run, the journals, the answers of the API
        hay = list(self.seen)
        for top in ("/etc/kaskad", "/run/kaskad", "/var/log", "/var/lib/kaskad"):
            for dirpath, _dirs, files in os.walk(self.path(top)):
                for fn in files:
                    try:
                        with open(os.path.join(dirpath, fn), "rb") as f:
                            hay.append(f.read().decode("utf-8", "replace"))
                    except OSError:
                        pass
        hay.append(self.child_err())
        hay.append(self.nw.calls_text())
        blob = "\n".join(hay)
        self.assertIn(self.nw.fp, blob)                                       # (the search sees the state)
        for secret in (nw.PASSWORD, nw.GH_KEY):
            self.assertNotIn(secret, blob)

    def test_key_path(self):
        sid = self.start(auth="key")
        self.wait_step(sid, "fp")
        self.answer(sid, "fp", 1)
        st = self.wait_step(sid, "key")
        line = st["line"]
        self.assertIn(" kaskad-setup:", line)
        self.assertTrue(line.startswith("restrict,expiry-time="))
        self.password(sid, status=409)                                        # no password on the way «ключ»
        with open(self.nw.R + "/root/.ssh/authorized_keys", "a") as f:
            f.write(line + "\n")
        self.answer(sid, "key", 1)
        self.wait_step(sid, "what")
        self.answer(sid, "what", WHAT)
        st = self.wait_step(sid, "started")
        with open(self.nw.R + "/root/.ssh/authorized_keys") as f:
            self.assertNotIn("kaskad-setup:", f.read())                       # Ш5 took the line away
        self.assertEqual(self.nodes()["nodes"][0]["id"], st["node"])

    def test_the_choice_is_checked_before_it_goes(self):
        sid = self.start()
        self.to_what(sid)
        bads = (dict(WHAT, accept_terms=False), dict(WHAT, products=["goamnezia", "x"]),
                dict(WHAT, products=["govless"], gv_mode="lite", gv_panel_port=80), dict(WHAT, ga_mode="pro"),
                dict(WHAT, group="../x"), dict(WHAT, extra=1), dict(WHAT, addr4="198.51.100.9"),
                dict(WHAT, products=["goamnezia", "govless"], ga_mode="pro", gv_mode="lite"))
        for bad in bads:
            doc = self.answer(sid, "what", bad, status=400)
            self.assertEqual(doc["code"], "bad", bad)
        # the process checks the same itself (a request past the panel)
        self.assertEqual(web.send({"op": "answer", "sid": sid, "step": "what", "value": dict(WHAT, ga_mode="pro")})
                         ["code"], "bad")
        self.assertEqual(self.state(sid)["state"]["step"], "what")           # still waiting: nothing was taken
        self.answer(sid, "fp", 1, status=409)                                 # an answer of another step
        self.post("/api/gw/nodes/add/cancel", {"sid": sid})
        self.wait_step(sid, "cancelled")
        self.no_record()

    def test_a_refusal_of_the_probe_says_its_code(self):
        self.nw.facts(mem_kb=1721 * 1024)
        sid = self.start()
        self.wait_step(sid, "fp")
        self.answer(sid, "fp", 1)
        self.wait_step(sid, "password")
        self.password(sid)
        st = self.wait_step(sid, "refused")
        self.assertEqual(st["code"], "E_MEM_LOW")
        self.assertIn("1721", st["text"])
        self.assertIn("1800", st["text"])
        self.assertEqual(self.nw.leftovers(), [])
        self.assertEqual([n["state"] for n in self.nodes()["nodes"]], ["refused"])     # as the CLI keeps it

    def test_a_dead_host_says_its_ssh_code_not_E_INTERNAL(self):
        """sshc.scan() runs before flow.add()'s own SshError handler: the window must not mask the code."""
        sid = self.post("/api/gw/nodes/add", {"host": "192.0.2.9", "port": 22, "auth": "password"})["sid"]
        st = self.wait_step(sid, "refused")
        self.assertEqual(st["code"], "E_SSH_CONNECT")
        self.assertNotIn("E_INTERNAL", self.child_err())

    def test_the_address_of_a_record_is_refused_by_it_with_its_id(self):
        """Stand 3.3.7.23 §5e: the address is already a node of Kaskad (a reinstalled server): refused by that record
        before any key — its own words, ``record`` (the id) for «Удалить ноду»; a refusal of the probe has no record."""
        store.add_node({"id": "n-c9a5bfac", "host": nw.HOST, "port": 22, "state": "ready", "enrolled": True, "code": None,
                        "detail": {}, "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}], "exits": []})
        st = self.wait_step(self.start(), "refused")
        self.assertEqual((st["code"], st["record"]), ("E_PRODUCT_PRESENT", "n-c9a5bfac"))
        self.assertNotIn("уже стоит", st["text"])
        # review 3.3.7.23 (e): the node as the panel names it (no name — its address), not its id; the panel's window —
        # «нажмите «Удалить ноду»», the button right below
        self.assertNotIn("n-c9a5bfac", st["text"])
        self.assertIn("«%s»" % nw.HOST, st["text"])
        self.assertIn("нажмите «Удалить ноду»", st["text"])
        store.drop_node("n-c9a5bfac")
        self.nw.facts(mem_kb=900000)
        sid = self.start()
        self.wait_step(sid, "fp")
        self.answer(sid, "fp", 1)
        self.wait_step(sid, "password")
        self.password(sid)
        st = self.wait_step(sid, "refused")
        self.assertEqual(st["code"], "E_MEM_LOW")
        self.assertNotIn("record", st)


class CancelTest(NodesWebCase):

    def test_cancel_at_every_question_leaves_nothing(self):
        for upto in ("fp", "password", "what"):
            sid = self.start()
            self.wait_step(sid, "fp")
            if upto in ("password", "what"):
                self.answer(sid, "fp", 1)
                self.wait_step(sid, "password")
            if upto == "what":
                self.password(sid)
                self.wait_step(sid, "what")
            doc = self.post("/api/gw/nodes/add/cancel", {"sid": sid})
            self.assertEqual(doc["state"]["step"], "cancelled", upto)
            self.no_record()
            self.assertEqual(self.procs[-1].wait(15), 0)

    def test_fp_no_is_a_cancel(self):
        sid = self.start()
        self.wait_step(sid, "fp")
        self.answer(sid, "fp", 2)
        self.assertEqual(self.wait_step(sid, "cancelled")["step"], "cancelled")
        self.no_record()

    def test_cancel_while_a_step_works(self):
        self.cfg["slow_check"] = 5
        sid = self.start()
        self.to_what(sid)
        self.answer(sid, "what", WHAT)
        end = time.time() + 20
        while self.state(sid)["state"]["lines"][-1:] != [tr("gw_nodes.ui.check")] and time.time() < end:
            time.sleep(0.05)
        doc = self.post("/api/gw/nodes/add/cancel", {"sid": sid})
        self.assertEqual(doc["state"]["step"], "cancelled")
        self.no_record()

    def test_expired_session(self):
        self.cfg["idle"] = 1
        sid = self.start()
        self.wait_step(sid, "fp")
        st = self.wait_step(sid, "cancelled", timeout=15)
        self.assertEqual(st["reason"], "expired")
        self.answer(sid, "fp", 1, status=409)
        self.no_record()


class SessionRulesTest(NodesWebCase):

    def test_two_sessions_and_cancel_the_other(self):
        sid = self.start()
        self.wait_step(sid, "fp")
        doc = self.post("/api/gw/nodes/add", {"host": "192.0.2.11", "port": 22, "auth": "password"}, status=409)
        self.assertEqual((doc["code"], doc["data"]["busy"], doc["data"]["host"]), ("busy", True, nw.HOST))
        self.assertEqual(self.nodes()["add"], {"active": True, "step": "fp", "host": nw.HOST})
        self.post("/api/gw/nodes/add/cancel", {"other": True})
        self.assertEqual(self.state(sid)["state"]["step"], "cancelled")
        sid2 = self.start()
        self.assertNotEqual(sid2, sid)
        self.state(sid, status=403)                                           # the first id is foreign now

    def test_foreign_ids(self):
        sid = self.start()
        self.wait_step(sid, "fp")
        for other in ("0" * 64, sid[:-1] + ("0" if sid[-1] != "0" else "1"), "", None, 5, "../" + sid):
            self.assertEqual(self.post("/api/gw/nodes/add/state", {"sid": other}, 403)["code"], "sid")
            self.assertEqual(self.answer(other, "fp", 1, status=403)["code"], "sid")
            self.assertEqual(self.post("/api/gw/nodes/add/cancel", {"sid": other}, 403)["code"], "sid")
        self.assertEqual(self.password("0" * 64, status=403)["code"], "sid")
        self.assertEqual(web.send({"op": "answer", "sid": "0" * 64, "step": "fp", "value": 1})["code"], "sid")
        self.assertEqual(web.send({"op": "cancel", "sid": "0" * 64})["code"], "sid")
        self.assertEqual(self.state(sid)["state"]["step"], "fp")             # untouched
        on_disk = web._read()
        self.assertNotIn(sid, json.dumps(on_disk))                            # only its sha256 is kept
        self.assertEqual(oct(os.stat(web.state_file()).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(web.run_dir()).st_mode & 0o777), "0o700")

    def test_the_writes_need_the_login_and_the_header(self):
        r = self.call("POST", "/api/gw/nodes/add", {"host": nw.HOST}, csrf=False)
        self.assertEqual(r.status, 403)
        r = self.call("POST", "/api/gw/nodes/add", {"host": nw.HOST}, tunnel=False)
        self.assertEqual(r.status, 401)
        r = self.call("POST", "/api/gw/nodes/add/password", raw_body=b"x\ny", csrf=False,
                      headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 403)
        r = self.call("POST", "/api/gw/nodes/add", {"host": nw.HOST}, headers={"Origin": "https://evil.example.com"})
        self.assertEqual(r.status, 403)
        for bad in ("not a host", "a" * 300, "-x-", "user@192.0.2.10", "10.0.0.1", "127.0.0.1", "192.168.1.1"):
            self.assertEqual(self.call("POST", "/api/gw/nodes/add", {"host": bad}).status, 400, bad)
        self.assertEqual(self.launched, [])


class RetakeTest(NodesWebCase):
    """NODE-RETAKE in the window: the node of another Kaskad — the step «retake» after the sign-in (phase «login»),
    the question and its two options from the server; the answer only with the session's id, a number of an option,
    at that step, an admin with the header; «Забрать ноду» — the choice and the installation go on, the node is this
    gateway's; «Отмена» — cancelled, nothing on the node, no record."""

    MGMT = ("/etc/kaskad-node/node.json", "/home/kaskad/.ssh/authorized_keys", "/etc/sudoers.d/kaskad-node",
            "/usr/local/sbin/kaskad-node")

    def mgmt(self):
        out = {}
        # k3-select: files=!* — the files of the sandbox node (a temp root), none of the repository
        for p in self.MGMT:
            with open(self.nw.R + p, "rb") as f:
                out[p] = f.read()
        return out

    def to_retake(self, node=True):
        self.nw.other_gateway(node=node)
        sid = self.start()
        self.wait_step(sid, "fp")
        self.answer(sid, "fp", 1)
        self.wait_step(sid, "password")
        self.password(sid)
        return sid, self.wait_step(sid, "retake")

    def test_take_it_in_the_window(self):
        sid, st = self.to_retake()
        self.assertEqual((st["phase"], st["waiting"], st["default"]), ("login", True, 2))
        self.assertEqual((st["question"], st["was"]), (tr("gw_nodes.ui.retake_q"), "other"))
        self.assertEqual(st["options"], [tr("gw_nodes.ui.retake_yes"), tr("gw_nodes.ui.cancel")])
        before = self.mgmt()
        # the answer: not with a foreign id, not off the options, not another step, not without the login or the header
        self.assertEqual(self.answer("0" * 64, "retake", 1, status=403)["code"], "sid")
        for bad in (3, 0, "1", True, None):
            self.answer(sid, "retake", bad, status=400)
        self.answer(sid, "what", WHAT, status=409)
        r = self.call("POST", "/api/gw/nodes/add/answer", {"sid": sid, "step": "retake", "value": 1}, tunnel=False)
        self.assertEqual(r.status, 401)
        r = self.call("POST", "/api/gw/nodes/add/answer", {"sid": sid, "step": "retake", "value": 1}, csrf=False)
        self.assertEqual(r.status, 403)
        self.assertEqual(self.state(sid)["state"]["step"], "retake")
        self.assertEqual(self.mgmt(), before)                              # nothing changed while it asks
        self.answer(sid, "retake", 1)
        self.assertNotIn("was", self.wait_step(sid, "what"))              # said only at its question
        self.answer(sid, "what", dict(WHAT, retake=True), status=400)    # the flag is no field of the choice
        self.answer(sid, "what", WHAT)
        st = self.wait_step(sid, "started")
        with open(self.nw.R + "/etc/kaskad-node/node.json") as f:
            self.assertEqual(json.load(f)["nid"], st["node"])
        with open(self.nw.R + "/home/kaskad/.ssh/authorized_keys") as f:
            ak = f.read()
        self.assertNotIn("n-ffffffff", ak)
        self.assertNotIn(nw.OTHER_PUBKEY.split()[1], ak)
        n = store.must(store.load(), st["node"])
        self.assertEqual((n["retake"]["by"], n["retake"]["was"]), ("panel", "other"))

    def test_what_was_left_in_its_own_words(self):
        """REV-NODE-RETAKE nit 2: only what a Kaskad left (no node.json) — the window draws «осталась от прежнего
        Kaskad» (``was`` «left»), the server says the same."""
        sid, st = self.to_retake(node=False)
        self.assertEqual((st["question"], st["was"]), (tr("gw_nodes.ui.retake_left_q"), "left"))
        self.answer(sid, "retake", 2)
        self.wait_step(sid, "cancelled")

    def test_cancel_leaves_the_node_and_no_record(self):
        sid, _st = self.to_retake()
        before = self.mgmt()
        self.answer(sid, "retake", 2)
        st = self.wait_step(sid, "cancelled")
        self.assertNotIn("code", st)
        self.assertEqual(self.nodes()["nodes"], [])
        self.assertEqual(self.mgmt(), before)
        self.assertEqual(store.tasks(), [])


class NodeCardTest(NodesWebCase):

    def installed(self, **what):
        sid = self.start()
        self.to_what(sid)
        self.answer(sid, "what", dict(WHAT, **what))
        return self.wait_step(sid, "started")

    def test_access_once_retry_and_delete(self):
        st = self.installed(ga_mode="lite_site", domain="vpn.example.com")
        t = flow.run(st["iid"], stop="access")
        self.assertEqual(t["step"], "access")
        n = self.nodes()["nodes"][0]
        self.assertEqual(n["access"], "pending")
        r = self.call("POST", "/api/gw/nodes/%s/access" % st["node"], {})
        self.assertEqual(r.status, 200, r)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        doc = r.json()
        self.assertTrue(doc["shown"])
        self.assertTrue(any("Pw-fake" in x for x in doc["lines"]))
        doc = self.post("/api/gw/nodes/%s/access" % st["node"], {})
        self.assertEqual((doc["shown"], doc["lines"]), (False, []))          # once
        self.assertNotIn("Pw-fake", json.dumps(self.nodes()))
        doc = self.post("/api/gw/nodes/%s/retry" % st["node"], {})
        self.assertEqual(doc["node"]["state"], "ready")
        r = self.call("DELETE", "/api/gw/nodes/%s" % st["node"])
        self.assertEqual(r.status, 200, r)
        self.assertEqual(r.json()["node"], st["node"])
        self.assertEqual(self.nodes()["nodes"], [])
        self.assertEqual(self.call("DELETE", "/api/gw/nodes/%s" % st["node"]).status, 404)

    def test_the_exits_of_the_node_carry_the_node(self):
        # W4 урезанный: строки GET /api/gw/exits (_node_marks) — у выходов управляемой ноды поле node и source, прочие
        # строки и поля не тронуты (пул тестов — FakeHooks, поэтому строки пула собраны здесь)
        from kaskad.panel import api as papi
        st = self.installed()
        flow.run(st["iid"])
        n = self.nodes()["nodes"][0]
        mine = [e["id"] for e in n["exits"]]
        self.assertTrue(mine)
        sub = {"kind": "sub", "sub": "s-1", "name": "sub.example.com"}
        rows = [{"id": x, "name": "a", "state": "alive"} for x in mine] + [{"id": "e-ffffffffff", "name": "b", "source": sub}]
        papi._node_marks(rows)
        for r in rows[:-1]:
            self.assertEqual(r["node"], {"id": n["id"], "name": n["host"], "managed": True, "host": n["host"], "tags": []})
            self.assertEqual(r["source"], {"kind": "node", "id": n["id"]})
            self.assertEqual((r["name"], r["state"]), ("a", "alive"))
        self.assertEqual(rows[-1], {"id": "e-ffffffffff", "name": "b", "source": sub})
        # маршрут GET /api/gw/exits ставит эти пометки (без вызова поле node не дойдёт до «Все выходы»)
        with mock.patch.object(papi, "_node_marks", wraps=papi._node_marks) as marks:
            self.assertEqual(self.call("GET", "/api/gw/exits").status, 200)
        self.assertEqual(marks.call_count, 1)
        self.assertEqual(self.call("DELETE", "/api/gw/nodes/%s" % n["id"]).status, 200)
        rows = [{"id": x} for x in mine]
        papi._node_marks(rows)
        self.assertEqual(rows, [{"id": x} for x in mine])

class PartUTest(NodesWebCase):
    """U2 через API панели (NODE-U1): адреса и продукты ноды (caps), выдать выход, удалить выход (и «только из Kaskad»,
    когда нода не ответила), «Удалить всё с ноды» службой, «Взять выходы» в окне добавления (Н-65). Ключ выхода — только
    в пуле: ни в одном ответе."""

    V4B = "192.0.2.20"

    def ready(self, **gi):
        sid = self.start()
        self.to_what(sid)
        self.answer(sid, "what", dict(WHAT))
        st = self.wait_step(sid, "started")
        flow.run(st["iid"])
        self.nw.goinstall(**gi)
        n = self.nodes()["nodes"][0]
        self.assertEqual(n["state"], "ready")
        return n

    def test_ip_check_needs_consent_and_uses_managed_target_only(self):
        n = self.ready()
        path = "/api/gw/nodes/%s/ip-check" % n["id"]
        with mock.patch.object(pnodes.iwtsy, "check", return_value={"verdict": "closed"}) as check:
            for invalid in ({}, {"consent": False}, {"consent": 1}, {"consent": True, "host": "example.org"},
                            {"consent": True, "port": 80}):
                self.post(path, invalid, 400)
            with mock.patch.object(pnodes.manage, "managed", return_value=False):
                self.post(path, {"consent": True}, 409)
            check.assert_not_called()
            store.update_node(n["id"], state="leg_down")
            doc = self.post(path, {"consent": True})
            self.assertEqual(doc["result"], {"verdict": "closed"})
            self.assertIn("live", doc)
            check.assert_called_once_with(n["addr4"], n["port"], consent=True, node_id=(n["id"], n["iid"]))
            check.side_effect = lambda *a, **kw: store.update_node(n["id"], addr4=self.V4B)
            self.post(path, {"consent": True}, 409)

    def test_caps_add_and_delete_an_exit(self):
        n = self.ready(extra_addrs=[self.V4B])
        u = "/api/gw/nodes/%s" % n["id"]
        r = self.call("GET", u + "/caps")
        self.assertEqual(r.status, 200, r)
        doc = r.json()
        # Н-92: «have» — по продукту (профиль по умолчанию) и по «goamnezia:<профиль>»; профили — те, что включены на ноде
        # (владелец 17.11: окно ставит AmneziaWG 3.1 — awg3)
        self.assertEqual([(a["addr"], a["have"]) for a in doc["addrs"]],
                         [(nw.HOST, {"goamnezia": True, "goamnezia:awg3": True}),
                          (nw.ADDR6, {"goamnezia": False, "goamnezia:awg3": False}),
                          (self.V4B, {"goamnezia": False, "goamnezia:awg3": False})])
        self.assertEqual(doc["products"], [{"id": "goamnezia", "version": "1.0.14", "can": True, "profiles": ["awg3"]}])
        r = self.call("POST", u + "/exits", {"product": "goamnezia", "addr": self.V4B, "profile": "awg2"})
        self.assertEqual((r.status, r.json()["code"]), (409, "E_UNSUPPORTED"))      # 2.0 не включён на ноде
        self.assertIn("Профиль awg2", r.json()["error"])
        r = self.call("POST", u + "/exits", {"product": "goamnezia", "addr": self.V4B})
        self.assertEqual(r.status, 200, r)
        doc = r.json()
        self.assertEqual((doc["exit"]["addr"], doc["existed"], len(doc["node"]["exits"])), (self.V4B, False, 2))
        for secret in ("PrivateKey", "PresharedKey", self.nw.hooks.added[-1][0]):
            self.assertNotIn(secret, r.text)
        r = self.call("POST", u + "/exits", {"product": "goamnezia", "addr": self.V4B})
        self.assertEqual((r.status, r.json()["code"]), (409, "E_EXIT_PRESENT"))
        for bad in ({"product": "x", "addr": self.V4B}, {"product": "goamnezia", "addr": self.V4B, "key": "k"},
                    {"product": "goamnezia"}, {"product": "goamnezia", "addr": self.V4B, "profile": "awg9"},
                    {"product": "govless", "addr": self.V4B, "profile": "awg2"}):
            self.assertEqual(self.call("POST", u + "/exits", bad).status, 400, bad)
        eid = doc["exit"]["id"]
        self.nw.set_plan({"user-del": {"before": 99}})
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            r = self.call("DELETE", u + "/exits/" + eid)
            self.assertEqual((r.status, r.json()["code"]), (409, "E_SSH_CONNECT"), r)
            self.assertEqual(dl.call_count, 0)                              # nothing changed until the person agrees
            r = self.call("DELETE", u + "/exits/" + eid + "?local=1")
            self.assertEqual((r.status, r.json()["on_node"]), (200, "kept"), r)
            self.assertEqual(dl.call_args[0][1], eid)
        self.assertEqual([e["id"] for e in self.nodes()["nodes"][0]["exits"]], [n["exits"][0]["id"]])
        self.assertEqual(self.call("DELETE", u + "/exits/e-00000000ff").status, 400)
        self.assertEqual(self.call("DELETE", u + "/exits/" + eid + "?rev=x").status, 400)

    def test_second_ipv6_refused_with_its_reason(self):
        n = self.ready(extra_addrs=["2001:db8:10::7"], docker_old=True)
        r = self.call("POST", "/api/gw/nodes/%s/exits" % n["id"], {"product": "goamnezia", "addr": "2001:db8:10::7"})
        self.assertEqual((r.status, r.json()["code"]), (409, "E_UNSUPPORTED"))
        self.assertIn("второму IPv6", r.json()["error"])
        self.assertEqual(r.json()["data"]["detail"]["what"], "feature:addr6")

    def test_delete_two_ways(self):
        n = self.ready()
        u = "/api/gw/nodes/%s" % n["id"]
        self.assertEqual(self.call("DELETE", u + "?mode=purge&keep_exits=1").status, 400)
        self.assertEqual(self.call("DELETE", u + "?mode=all").status, 400)
        with mock.patch("kaskad.gw.ops.exit_del"), mock.patch.object(flow, "service_start") as svc:
            r = self.call("DELETE", u + "?mode=purge")
        self.assertEqual(r.status, 200, r)
        self.assertEqual(svc.call_args[0][1], n["iid"])                     # the rollback goes as the service
        doc = r.json()
        self.assertTrue(doc["purging"])
        self.assertEqual((doc["row"]["state"], doc["row"]["running"], doc["row"]["step"]), ("purging", True, None))
        self.assertEqual(self.call("POST", "/api/gw/nodes/%s/exits" % n["id"],
                                   {"product": "goamnezia", "addr": nw.ADDR6}).status, 409)   # one action at a time
        flow.run(n["iid"])                                                  # the service: the rollback, the unenroll
        doc = self.nodes()
        self.assertEqual(doc["nodes"], [])
        # Н-78: the window that started it says the end — what went, what stayed on the node
        self.assertEqual([(x["id"], x["kept"]) for x in doc["purged"]], [(n["id"], 0)])
        self.assertIn("пользователь kaskad и посредник goKaskad K-3", doc["purged"][0]["lines"][0])
        self.assertEqual(doc["purged"][0]["lines"][1], "Об оставшемся на ноде goInstaller не сообщил.")

    def test_take_in_the_window(self):
        """Н-65: the product stands — the window takes its exits ({take: true}); «Удалить всё с ноды» is not offered."""
        self.nw.goinstall()
        sid = self.start()
        st = self.to_what(sid)
        self.assertEqual(st["facts"]["products"]["goamnezia"], "1.0.14")
        self.answer(sid, "what", {"take": True, "families": [4]})
        self.wait_step(sid, "started")
        n = self.nodes()["nodes"][0]
        self.assertEqual((n["state"], n["installed_by_kaskad"], len(n["exits"])), ("ready", False, 1))
        r = self.call("DELETE", "/api/gw/nodes/%s?mode=purge" % n["id"])
        self.assertEqual(r.status, 400, r)
        self.assertIn("ставил goKaskad K-3", r.json()["error"])

    def test_cannot_take_said_at_the_choice(self):
        """Н-75: the product stands without the caps — the step «what» says it before the choice (facts.take_no: the
        window shows «Взять выходы» unavailable with this reason) and {take} is refused there, the node untouched."""
        self.nw.goinstall(installed={"goamnezia": {"version": "1.0.13", "mode": "lite", "caps": []}})
        sid = self.start()
        st = self.to_what(sid)
        self.assertEqual(st["facts"]["take_no"]["code"], "E_CAPS_OLD")
        self.assertEqual(st["facts"]["take_no"]["text"], "goAmnezia Pro на ноде не сообщает, что умеет выдавать "
                                                         "выходы — обновите его через goInstaller (ветка test).")
        doc = self.answer(sid, "what", {"take": True, "families": [4]}, status=400)
        self.assertEqual(doc["error"], st["facts"]["take_no"]["text"])
        self.assertEqual(self.state(sid)["state"]["step"], "what")           # still waiting: nothing was taken
        self.assertNotIn("kaskad-node", self.nw.calls_text().replace("kaskad-node.", ""))

    def test_take_fine_has_no_reason(self):
        self.nw.goinstall()
        sid = self.start()
        self.assertIsNone(self.to_what(sid)["facts"]["take_no"])

    def test_product_present_without_take_is_the_old_refusal(self):
        self.nw.goinstall()
        sid = self.start()
        self.to_what(sid)
        doc = self.answer(sid, "what", dict(WHAT), status=400)             # the window checks it before the node
        self.assertIn("уже стоит goAmnezia Pro 1.0.14", doc["error"])
        self.answer(sid, "what", {"take": True, "families": [4], "ga_mode": "lite"}, status=400)   # take: nothing else

    def test_pending_rollback_refuses_window_before_what(self):
        pend = "0123456789abcdef"
        ik = self.nw.R + "/opt/go-installer/install-key/" + pend
        os.makedirs(ik, exist_ok=True)
        with open(ik + "/journal.json", "w") as f:
            f.write("{}")
        self.nw.goinstall(installed={"goamnezia": {"version": "1.0.14", "mode": "lite", "caps": []}})
        sid = self.start()
        self.wait_step(sid, "fp")
        self.answer(sid, "fp", 1)
        self.wait_step(sid, "password")
        self.password(sid, nw.PASSWORD)
        st = self.wait_step(sid, "refused")
        self.assertEqual(st["code"], "E_ROLLBACK_PENDING")
        self.assertIn("goinstall --install-key rollback --iid " + pend, st["text"])

        # web.what_opts also blocks installing govless if facts carry pending_rollback, and blocks partial goamnezia.
        facts = {"v4": [nw.HOST], "v6": [], "products": {"goinstaller": "1.3.6", "goamnezia": "unknown", "govless": None},
                 "pending_rollback": pend, "partial_products": ["goamnezia"]}
        with self.assertRaises(Exception) as cm:
            web.what_opts(dict(WHAT, products=["govless"], gv_mode="lite"), facts)
        self.assertIn(pend, str(cm.exception))
        facts_partial = dict(facts, pending_rollback=None)
        with self.assertRaises(Exception) as cm2:
            web.what_opts(dict(WHAT, products=["goamnezia"], ga_mode="lite"), facts_partial)
        self.assertIn("незавершённая установка", str(cm2.exception))
        with self.assertRaises(Exception) as cm3:
            web.what_opts({"take": True, "families": [4]}, facts_partial)
        self.assertIn("незавершённая установка", str(cm3.exception))


class StageTest(NodesWebCase):
    """The ring of the step «Установка» (W2.0): the stages from the files of the node, numbers only."""

    def test_stages(self):
        node = {"state": "transfer", "exits": []}
        self.assertEqual(web.stage(node, {"step": "transfer", "sent": [3 << 20, 8 << 20]})["stage_part"], 0.375)
        self.assertIn("3", web.stage(node, {"step": "transfer", "sent": [3 << 20, 8 << 20]})["fact"])
        s = web.stage({"state": "installing"}, {"step": "wait", "progress": {"step": "<b>x</b>", "index": 2,
                                                                              "total": 8}})
        self.assertEqual((s["stage"], s["stage_part"]), (3, 0.25))
        self.assertNotIn("<b>", s["fact"])                                    # the node's own words never shown
        self.assertEqual(web.stage({"state": "binding"}, {"step": "exits"})["stage"], 4)
        self.assertEqual(web.stage({"state": "legs", "exits": [{}]}, {"step": "exits"})["stage"], 5)
        s = web.stage({"state": "failed", "bound": True}, {"step": "cleanup", "started": True})
        self.assertEqual((s["stage"], s["error"]), (4, True))
        for step in ("cleanup", "failed"):
            for marks, expected in (({}, 2), ({"wait_since": 12}, 3), ({"code": "E_INSTALL_FAILED"}, 3)):
                s = web.stage({"state": "failed"}, dict(marks, step=step, started=False))
                self.assertEqual((s["stage"], s["error"]), (expected, True))
        self.assertEqual(web.stage(session={"phase": "setup", "step": "working"})["stage"], 1)
        self.assertIsNone(web.stage(session={"phase": "check", "step": "working"}))
        bad = web.stage(node, {"step": "transfer", "sent": [True, "x"]})
        self.assertEqual(bad["stage_part"], 0.0)

    def test_one_main_count(self):
        """Н-100 (круг 14): the ring says «Установка 3 из 5»; the line under it was «Шаг установки 4 из 6» — a second
        count of the same word. The line is the product's own step, said so and lower-case: «шаг продукта 4 из 6»."""
        from kaskad import i18n
        for lang, want in (("ru", "шаг продукта 4 из 6"), ("en", "product step 4 of 6")):
            with i18n.use_lang(lang):
                s = web.stage({"state": "installing"}, {"step": "wait", "progress": {"index": 4, "total": 6}})
            self.assertEqual((s["stage"], s["fact"]), (3, want), lang)
            self.assertNotIn("установк", s["fact"].lower())
            self.assertNotIn("install", s["fact"].lower())


class SessionUnitTest(NodesWebCase):

    def test_no_cancel_after_setup_began_and_a_password_only_when_asked(self):
        s = web.Session({"sid": web._hash("a" * 64), "lines": []})
        sid = "a" * 64
        self.assertEqual(s.take({"op": "password", "sid": sid}, memoryview(b"pw"))["code"], "not_now")
        s.waiting = "password"
        self.assertEqual(s.take({"op": "password", "sid": sid}, memoryview(b"p\nw"))["code"], "bad")
        self.assertEqual(s.take({"op": "password", "sid": sid}, memoryview(b"\xff"))["code"], "bad")
        self.assertEqual(s.take({"op": "password", "sid": sid}, memoryview(b"pw"))["ok"], True)
        s.past = True
        self.assertEqual(s.take({"op": "cancel", "sid": sid}, b"")["code"], "too_late")
        self.assertEqual(s.take({"op": "cancel", "force": True}, b"")["code"], "too_late")
        buf = bytearray(b"secret")
        web._zero(buf)
        self.assertEqual(buf, bytearray(6))

    def test_foreign_strings_are_cleaned(self):
        """W3: what the node and flow say reaches the state (and the window) only through result.clean."""
        s = web.Session({"sid": web._hash("a" * 64), "lines": []})
        ui = web.WebUi(s)
        ui.say("<b>hi</b>\x1b[2J one\ntwo")
        ui.seen("hostkey", {"fp": "SHA256:ab<script>x</script>", "type": "ssh-ed25519\x07"})
        ui.show_secret(["user <i>root</i>\x00"])
        got = list(s.st["lines"]) + [s.st["fp"], s.st["key_type"]] + list(ui.shown)
        self.assertEqual([v for v in got if re.search(r"[<>\x00-\x1f\x7f]", v)], [])
        self.assertIn("one two", s.st["lines"][-1])


@unittest.skipUnless(shutil.which("node"), "нет node")
class PartTest(unittest.TestCase):
    """pages/nodes.js registers under the rule of K.part (app.js: a def with ``build``) — a part without it was refused
    and the window never opened (found by the smoke in Chrome, NODE-W1)."""
    STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lib", "kaskad",
                          "panel", "static")

    def test_the_part_registers(self):
        with open(os.path.join(self.STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        rule = re.search(r"function part\(name, def\) \{\n\s*if \((.*)\) \{", app)
        self.assertIsNotNone(rule)
        self.assertIn('typeof def.build !== "function"', rule.group(1))
        script = r"""
globalThis.window = globalThis;
let got = null;
window.KaskadPanel = { el: () => ({}), t: (k) => k, U: {}, API: { nodes: {} }, part: (name, def) => { got = [name, typeof def.build, typeof def.open]; return true; } };
require(process.argv[process.argv.length - 1]);
console.log(JSON.stringify(got));
"""
        r = subprocess.run(["node", "-e", script, os.path.join(self.STATIC, "pages", "nodes.js")], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:300])
        self.assertEqual(json.loads(r.stdout.decode()), ["nodes", "function", "function"])

    def test_all_exits_show_a_node_as_one_row(self):
        """W4 урезанный: «Все выходы» — выходы ноды одной строкой (XT group с её выходами внутри); сводка «работают N из
        M» — по состоянию выходов (exRowSt, как счётчики раздела), своего здоровья у ноды нет."""
        with open(os.path.join(self.STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        table = app[app.index("  function exitsTable(rows, starting, held, q) {"):app.index("    list.append(XT().cols(groups));")]
        # NODE-W5: нода — дерево (группа gx-xt--tree): её выходы — обычные строки выходов с узлом дерева, последний — углом
        self.assertIn('XT().group(exNodeXRow(r.node, xs, null, q), xs.map((x, i) => one(x, i === xs.length - 1 ? "end" : "mid"))', table)
        self.assertIn('g.classList.add("kk-exit", "gx-xt--tree");', table)
        self.assertIn("if (!r.node) { groups.push(one(r)); return; }", table)
        fn = re.search(r"\n  function exNodeSt\(xs\) \{\n.*?\n  \}\n", app, re.S).group(0)
        script = r"""
const t = (k, o) => k + (o ? ":" + o.a + "/" + o.n : ""), fmtInt = (n) => String(n);
const exRowSt = (r) => ({ k: r.k });
%s
const out = [["ok", "ok"], ["ok", "bad", "ok"], ["bad", "bad"], ["other", "other"], ["bad", "other"]].map((ks) => {
  const s = exNodeSt(ks.map((k) => ({ k }))); return [s.dot, s.w, s.full];
});
console.log(JSON.stringify(out));
""" % fn
        r = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:300])
        self.assertEqual(json.loads(r.stdout.decode()), [
            ["on", "nd.up", "nd.up"],
            ["warn", "nd.liveOf:2/3", "nd.someUp:2/3"],
            ["bad", "nd.noneUp", "nd.noneUp"],
            ["", "nd.liveOf:0/2", "nd.someUp:0/2"],
            ["bad", "nd.noneUp", "nd.noneUp"]])

    def js(self, script):
        r = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:600])
        return json.loads(r.stdout.decode().strip().splitlines()[-1])

    def app_parts(self, *names):
        """The source of these functions / constants of app.js (two-space top level of the closure)."""
        with open(os.path.join(self.STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        out = []
        for name in names:
            m = re.search(r"\n  (?:async )?function %s\(.*?\n  \}\n" % re.escape(name), app, re.S) or \
                re.search(r"\n  const %s = .*?;\n" % re.escape(name), app)
            self.assertIsNotNone(m, name)
            out.append(m.group(0))
        return "".join(out)

    def test_all_exits_hold_a_node_being_removed(self):
        """Н-77: «Все выходы» — the node whose exits left the pool stays a row while its rollback goes («удаляется»), when
        it failed («не убрано», the server's word in the tip) and when this window started it and the server has not
        answered yet; a node that still has exit rows is not doubled; a node that works is not held."""
        src = self.app_parts("ND_PURGE", "ND_DELETING", "ndDeleting", "ndGoing", "exGoingSt", "exPurgeSt", "exHeldSt", "exHeld")
        out = self.js(r"""
const t = (k) => k;
const ndBad = (n) => n.halted || ["check", "transfer", "installing", "binding", "legs", "ready", "purging"].indexOf(n.state) < 0;
const ndWord = (n) => { const s = String(n.text || ""), i = s.indexOf(": "); return i > 0 ? s.slice(0, i) : s; };
let DATA = null;
const nodesData = () => DATA;
%s
DATA = { nodes: [{ id: "a", state: "purging" }, { id: "b", state: "stuck", text: "не удалось убрать за собой: X" },
  { id: "c", state: "ready" }, { id: "d", state: "ready" }, { id: "e", state: "purging" }] };
ND_PURGE.set("d", "host-d");
const held = exHeld([{ id: "x1", node: { id: "e" } }, { id: "x2", node: null }]).map((n) => n.id);
console.log(JSON.stringify([held, exHeldSt(DATA.nodes[0]), exHeldSt(DATA.nodes[1]), exHeldSt(DATA.nodes[3])]));
""" % src)
        self.assertEqual(out, [["a", "b", "d"],
                               {"dot": "", "w": "nd.purgingW", "full": "nd.purgingFull"},
                               {"dot": "bad", "w": "nd.stuckW", "full": "не удалось убрать за собой"},
                               {"dot": "", "w": "nd.purgingW", "full": "nd.purgingFull"}])
        with open(os.path.join(self.STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        lst = app[app.index("  function exitsList() {"):app.index("  PAGES.exits = {")]
        # NODE-W5: held nodes pass the same search and tag (exHeldShown: «Работают» hides them, as before)
        self.assertIn("const held = exHeldShown(v.rows);", lst)
        self.assertIn("if (!v.rows.length && !held.length) {", lst)              # an empty pool with it — not «пусто»
        self.assertIn("exitsTable(rows, v.starting, held, v.q)", lst)
        self.assertIn('return P.exits.f === "ok" ? [] : exHeld(rows).filter(', app)

    def test_purge_toast_at_once_and_its_end(self):
        """Н-77, Н-78: the toast of «Удалить всё с ноды» at the answer of the question (not after the server's answer);
        the record gone — the end of the server in a window (what went, what stayed), once, only for this window's."""
        src = self.app_parts("ND_PURGE", "ndPurgeOf", "ndPurgedNotice", "ndPurgeSeen", "ND_DELETING", "ndDel", "ndNamed", "ndShown")
        out = self.js(r"""
const t = (k, o) => k + (o && o.name ? ":" + o.name : "");            // round 15 Н-123: the title names the node
const SM = () => false, hitSafe = () => true;
const arr = (v) => (Array.isArray(v) ? v : []);
const said = [];
const noticeDialog = (o) => said.push(["notice", o.title, o.sub, o.text, o.list, o.tone]);
const toast = (a, b, k) => said.push(["toast", a, b, k]);
const showError = (e) => said.push(["error", e.message]);
const ndDelChoice = async () => "purge";
const loadAll = () => said.push(["load"]);
const scheduleRefresh = () => {};
const nodesData = () => null, ndHdrSync = () => {};                   // NODE-HDR: the header mark (tests/test_node_hdr.py)
const API = { nodes: { del: async () => { said.push(["request"]); return { purging: true }; } } };
%s
(async () => {
  await ndDel({ id: "n-1", host: "192.0.2.10", name: "Хельсинки" });
  ndPurgeSeen({ nodes: [{ id: "n-1" }], purged: [] });                       // still there: nothing
  ndPurgeSeen({ nodes: [], purged: [{ id: "n-1", lines: ["gone", "kept"], kept: 3 }, { id: "n-2", lines: ["x"], kept: 0 }] });
  ndPurgeSeen({ nodes: [], purged: [{ id: "n-1", lines: ["gone", "kept"], kept: 3 }] });   // said once
  console.log(JSON.stringify(said));
})();
""" % src)
        self.assertEqual(out, [["toast", "nd.purging", "nd.purgingD", "info"], ["request"], ["load"],
                               ["notice", "nd.purgedT:Хельсинки", "192.0.2.10", "gone", ["kept"], "warning"]])

    def test_node_plaque_says_the_reason_once(self):
        """Н-76: the word of the state is in the row; the plaque of the expanded row says the reason, not the word again
        («отказ, на ноде ничего не менялось» twice); a node being removed says the rollback goes (Н-77)."""
        src = self.app_parts("ND_PURGE", "ND_DELETING", "ndDeleting", "ndLabelable", "ndWord", "ndWhy", "ndCodeShown", "arr", "ND_COMPAT_HEALED", "ndCanProbe", "ndSub")
        out = self.js(r"""
const t = (k) => k;
const U = new Proxy({}, { get: (_o, name) => (...args) => ({ u: name, args }) });
const ndBad = (n) => n.halted || ["check", "ready", "purging"].indexOf(n.state) < 0;
const ndLive = () => ({ all: 0, live: 0, rows: [] });
const ndCanAdd = () => false;
%s
const base = { exits: [], left: [], kept: [], access: "", running: false, halted: false, reachText: "" };
const refused = ndSub(Object.assign({}, base, { state: "refused", code: "E_CAPS_OLD",
  text: "отказ, на ноде ничего не менялось: goAmnezia Pro на ноде не сообщает, что умеет выдавать выходы" }));
const purging = ndSub(Object.assign({}, base, { state: "purging", running: true, text: "удаляется с ноды" }));
console.log(JSON.stringify([refused[0].u, refused[0].args.slice(0, 2), purging.map((x) => x.u + ":" + x.args[0])]));
""" % src)
        self.assertEqual(out, ["al", ["danger", "goAmnezia Pro на ноде не сообщает, что умеет выдавать выходы"],
                               ["p:nd.purgingD"]])

    def test_add_exit_offers_the_profiles_of_the_node(self):
        """Н-92: «Добавить выход» of goAmnezia Pro with 3.1 and 2.0 on — a choice of the profile (titles AmneziaWG 3.1 /
        2.0, the first chosen); the address where an exit of THAT profile is — not chosen; the request carries the
        profile; goVLESS — no profile in the request; one profile — no choice."""
        src = self.app_parts("ND_XDEL", "ndExitAdd", "ndNamed", "ndShown")
        out = self.js(r"""
const t = (k, o) => k + (o && o.addr ? ":" + o.addr : "");
const SM = () => false, hitSafe = () => true;                          // round 15 Н-115: the subtitle names the node
const arr = (v) => (Array.isArray(v) ? v : []), isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const ndTitle = (id) => id, ndErr = (e) => ({ err: e.message });
const U = { p: (x) => ({ p: x }), al: (...a) => ({ al: a[1] }), radio: (items, o) => ({ radio: o.aria, items }),
  btn: (label, kind, fn) => ({ btn: label, fn, setAttribute() {} }) };
let body = [], foot = [];
const d = { box: { isConnected: true }, body: { replaceChildren: (...x) => { body = x; } }, setFoot: (f) => { foot = f; }, close() {} };
const openDialog = () => d, toast = () => {}, loadAll = () => {};
const ND_XADD = new Map(), ndHdrSeen = new Map(), ndHdrFail = new Map(), ndHdrSync = () => {}, nodesData = () => null, scheduleRefresh = () => {};   // NODE-HDR
const sent = [];
let CAPS = null;
const API = { nodes: { caps: async () => CAPS, exitAdd: async (id, b) => { sent.push(b); return { existed: false, legs: true }; } } };
%s
const radios = () => body.filter((x) => x && x.radio).map((x) => [x.radio, x.items.map((i) => [i.title, !!i.on, !!i.dis])]);
const go = () => foot[foot.length - 1];
(async () => {
  const out = [];
  CAPS = { addrs: [{ addr: "192.0.2.10", family: 4, have: { goamnezia: true, "goamnezia:awg3": true, "goamnezia:awg2": false } },
                   { addr: "2001:db8::2", family: 6, have: { goamnezia: true, "goamnezia:awg3": true, "goamnezia:awg2": true } }],
           products: [{ id: "goamnezia", version: "1.0.14", can: true, profiles: ["awg3", "awg2"] }] };
  await ndExitAdd({ id: "n-1", host: "h" });
  out.push(radios(), go().disabled);                                    // 3.1 есть на обоих адресах — нечего выбрать
  body.find((x) => x && x.radio === "nd.exitProfile").items[1].pick();  // 2.0
  out.push(radios());
  await go().fn();
  CAPS = { addrs: [{ addr: "192.0.2.10", family: 4, have: { goamnezia: false, "goamnezia:awg2": false } }],
           products: [{ id: "goamnezia", version: "1.0.14", can: true, profiles: ["awg2"] }] };
  await ndExitAdd({ id: "n-1", host: "h" });
  out.push(radios().map((r) => r[0]));
  await go().fn();
  CAPS = { addrs: [{ addr: "192.0.2.10", family: 4, have: { govless: false } }], products: [{ id: "govless", version: "1.5.0", can: true }] };
  await ndExitAdd({ id: "n-1", host: "h" });
  await go().fn();
  out.push(sent);
  console.log(JSON.stringify(out));
})();
""" % src)
        self.assertEqual(out[0], [["nd.exitProfile", [["ibt.awg3", True, False], ["ibt.awg2", False, False]]],
                                  ["nd.exitAddr", [["192.0.2.10", False, True], ["2001:db8::2", False, True]]]])
        self.assertTrue(out[1])
        self.assertEqual(out[2][1], ["nd.exitAddr", [["192.0.2.10", True, False], ["2001:db8::2", False, True]]])
        self.assertEqual(out[3], ["nd.exitAddr"])                              # one profile: no choice
        self.assertEqual(out[4], [{"product": "goamnezia", "addr": "192.0.2.10", "profile": "awg2"},
                                  {"product": "goamnezia", "addr": "192.0.2.10", "profile": "awg2"},
                                  {"product": "govless", "addr": "192.0.2.10"}])
        for lang, word in (("ru", "Профиль AmneziaWG"), ("en", "AmneziaWG profile")):
            with open(os.path.join(self.STATIC, "i18n-%s.js" % lang), encoding="utf-8") as f:
                self.assertIn('"nd.exitProfile": "%s"' % word, f.read())

    def test_nodes_are_read_again_while_a_purge_goes(self):
        """Н-87: «Удалить всё с ноды» — the list of nodes is read again by itself (every answer arms the next look):
        3 s while a node is installed or removed, 5 s while this window waits for the end; the end (the record gone)
        stops it; a hidden tab — no request; a node seen «удаляется» after a reload is waited for too. NODE-HDR: the
        header mark shows a node's course on every page — another page polls too (tests/test_node_hdr.py)."""
        src = self.app_parts("ND_PURGE", "ndPurgeOf", "ND_POLL_MS", "ndPoll")
        out = self.js(r"""
const timers = [];
globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
globalThis.clearTimeout = (id) => { if (id) timers[id - 1].fn = null; };
const S = { page: "exits" }, document = { hidden: false }, authGate = null;
let ndTimer = 0, DATA = null;
const nodesData = () => DATA;
const loads = [];
const load = (k, o) => { loads.push(k + ":" + !!(o && o.auto)); return Promise.resolve(); };
%s
const armed = () => timers.filter((x) => x.fn).map((x) => x.ms);
const fire = () => { const x = timers.filter((y) => y.fn).pop(); const f = x.fn; x.fn = null; f(); };
const out = [];
DATA = { nodes: [{ id: "a", host: "h-a", state: "ready", running: false }] };
ndPoll(DATA); out.push(armed());                                     // nothing goes: no look
ND_PURGE.set("a", "h-a");                                            // «Удалить всё с ноды» pressed in this window
ndPoll(DATA); out.push(armed()); fire(); out.push(loads.slice());
DATA = { nodes: [{ id: "a", host: "h-a", state: "purging", running: true }] };
ndPoll(DATA); out.push(armed());
S.page = "users"; fire(); out.push(loads.length);                    // NODE-HDR: another page polls too
S.page = "exits"; ndPoll(DATA); document.hidden = true; fire(); out.push([loads.length, armed()]);
document.hidden = false;
ND_PURGE.clear();
DATA = { nodes: [{ id: "b", host: "h-b", state: "purging", running: true }] };       // after a reload of the page
ndPoll(DATA); out.push([...ND_PURGE.keys()]);
DATA = { nodes: [] }; ND_PURGE.clear();                                // the end said (ndPurgeSeen took it)
ndPoll(DATA); out.push(armed());
console.log(JSON.stringify(out));
""" % src)
        self.assertEqual(out, [[], [5000], ["nodes:true"], [3000], 2, [2, []], ["b"], []])
        with open(os.path.join(self.STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        self.assertIn('defRes("nodes", API.nodes.list, normNodes, { optional: true, after: (d) => { ndPurgeSeen(d); ndPoll(d); ndHdrSync(d); } });', app)

    def test_exit_of_a_node_is_deleted_as_an_exit(self):
        """Н-76: an exit of a node — «Удалить выход» (the menu and the confirmation), not «Удалить ключ»."""
        src = self.app_parts("exMenu", "ndExitDelCA")
        out = self.js(r"""
const t = (k, o) => k + (o && o.name ? ":" + o.name : "");
const exitOwn = () => true, openExitDetail = () => {}, renameExit = () => {}, copyText = () => {};
const exitActsDone = (key) => key, exitDelName = (r) => r.name, exitDelWarn = () => "", ndExitDel = () => {};
const exitDelCA = (r, o) => o;
%s
const m = exMenu({ id: "e-1", name: "k-1", enabled: true, node: { id: "n-1" } }, {}).map((x) => x.label);
const k = exMenu({ id: "e-2", name: "key", enabled: true, node: null }, {}).map((x) => x.label);
const ca = ndExitDelCA({ id: "e-1", name: "k-1" });
console.log(JSON.stringify([m.indexOf("nd.exitDel") >= 0, k.indexOf("ex.delKey") >= 0, ca.label, ca.anywayLabel, ca.question]));
""" % src)
        self.assertEqual(out, [True, True, "nd.exitDel", "nd.exitDelLow", "nd.exitDelQ:k-1"])
        for lang, word in (("ru", "Удалить выход"), ("en", "Delete exit")):
            with open(os.path.join(self.STATIC, "i18n-%s.js" % lang), encoding="utf-8") as f:
                self.assertIn('"nd.exitDel": "%s"' % word, f.read())

    def run_window(self, state):
        """Run the window up to the state the session answers (the address step pressed «Дальше»)."""
        script = r"""
globalThis.window = globalThis;
window.addEventListener = () => {};
globalThis.document = { createTextNode: (x) => ({ text: x }) };
const mk = (name, args) => ({ u: name, args, disabled: false, setAttribute() {}, replaceChildren() {}, focus() {}, click() {} });
const U = new Proxy({}, { get: (_o, name) => (...args) => mk(name, args) });
let body = [], foot = [], def = null;
// body and foot: the frame on screen is compared with the new one (NODE-STILL) — empty here, so every frame is new
const d = { box: { isConnected: true, focus() {}, querySelector: () => ({}) }, body: { childNodes: [], querySelectorAll: () => [], replaceChildren: (...x) => { body = x; } },
  foot: { childNodes: [], querySelectorAll: () => [] }, setFoot: (f) => { foot = f; }, close() {} };
window.KaskadPanel = { el: (tag, attrs, ...kids) => ({ tag, attrs, kids }), t: (k) => k, tn: (k) => k, U, icon: () => ({}),
  isPhone: () => false, openDialog: () => d, load: () => {}, R: {}, part: (name, x) => { def = x; return true; },
  API: { nodes: { add: async () => ({ sid: "s", state: %s }), state: () => new Promise(() => {}), cancel: async () => ({}) } } };
require(process.argv[process.argv.length - 1]);
def.open({});
const next = foot.find((x) => x && x.u === "btn" && x.args[0] === "nw.next");
next.args[2]();
setTimeout(() => console.log(JSON.stringify(body)), 20);
""" % json.dumps(state)
        r = subprocess.run(["node", "-e", script, os.path.join(self.STATIC, "pages", "nodes.js")], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:600])
        return json.loads(r.stdout.decode().strip().splitlines()[-1])

    def test_fingerprint_step_speaks_of_the_way_in(self):
        """Н-72: «Ключом» — the step of the fingerprint does not promise the root password."""
        fp = {"step": "fp", "waiting": True, "fp": "SHA256:" + "A" * 43, "key_type": "ssh-ed25519", "host": "192.0.2.10",
              "port": 22}
        key = json.dumps(self.run_window(dict(fp, auth="key")))
        self.assertIn('"nw.fpLaterKey"', key)
        self.assertNotIn('"nw.fpLater"', key)
        pw = json.dumps(self.run_window(dict(fp, auth="password")))
        self.assertIn('"nw.fpLater"', pw)
        for lang in ("ru", "en"):
            with open(os.path.join(self.STATIC, "pages", "nodes-i18n-%s.js" % lang), encoding="utf-8") as f:
                self.assertIn('"nw.fpLaterKey"', f.read())

    def test_take_unavailable_with_its_reason_before_the_choice(self):
        """Н-75: the probe said the product cannot give exits — «Взять выходы» is unavailable with the reason at once (not
        a refusal after the press) and not chosen; the first option where nothing stands is chosen instead."""
        st = {"step": "what", "phase": "what", "waiting": True, "host": "192.0.2.10", "port": 22, "auth": "key",
              "facts": {"os": "ubuntu-24.04", "mem_mb": 2000, "v4": ["192.0.2.10"], "v6": [], "ufw": {},
                        "products": {"goinstaller": "1.3.2", "goamnezia": "1.0.14", "govless": None},
                        "take_no": {"code": "E_CAPS_OLD", "text": "WHY"}}}

        def items(body):
            radio = [x for x in body if isinstance(x, dict) and x.get("u") == "radio"]
            return dict((i["title"], (i.get("on"), i.get("dis"), i.get("note"))) for i in radio[0]["args"][0])
        got = items(self.run_window(st))
        self.assertEqual(got["nw.take"], (False, True, "WHY"))
        self.assertEqual(got["goVLESS"][0:2], (True, False))
        self.assertEqual(got["goAmnezia Pro"][0:2], (False, True))
        st["facts"]["take_no"] = None
        got = items(self.run_window(st))
        self.assertEqual(got["nw.take"][0:2], (True, False))                # can: chosen as before
