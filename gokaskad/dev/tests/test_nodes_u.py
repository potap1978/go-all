"""Part U of the exit nodes (SPEC-exit-node-web-manual-2026-11-12, U1–U3; NODE-U1) offline: «Выдать ещё выход», «Удалить
выход», «Удалить ноду» two ways, a node whose product stands already («взять выходы»), and the findings of the stand
Н-64 («Проверить снова» checks for real), Н-65 (a node removed from Kaskad is added again), Н-66 (the people routed
through the node named before the answer), Н-67 (the changed host key named; no wrong advice). The node — the sandbox
of tests/nodes_world.py with the real mediator (kaskad-node 1.1.0) and the stub of goInstaller 1.3.2 (``caps``,
``user-add``, ``user-del`` of the forms U1–U1.2); the products' answers — of the forms goVLESS 6a49428 and goAmnezia Pro
60c790a give. Secrets: the key of a new exit is nowhere but the pool."""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import hashlib
import io
import json
import os
import unittest
from unittest import mock

from kaskad.errors import ConflictError, KaskadError
from kaskad.gw.nodes import agent, flow, manage, result, scripts, store
from kaskad.i18n import use_lang as i18n_lang
from tests import nodes_world as nw
from tests.test_nodes_agent import AgentCase
from tests.test_nodes_flow import FlowCase

V4B = "192.0.2.20"                       # a second public IPv4 of the node
V6B = "2001:db8:10::7"                   # a second public IPv6


def tail(a):
    return hashlib.sha256(a.encode()).hexdigest()[:4]


class Door(AgentCase):
    """kaskad-node 1.1.0: caps, user-add, user-del through the forced command (К13.2 + U1)."""

    def test_no_goinstaller(self):
        r = self.call("caps")
        self.assertEqual((r["ok"], r["code"], r["detail"]), (False, "E_PRODUCT_MISSING", {"product": "goinstaller"}))
        self.assertEqual(self.code("user-add goamnezia", b'{"contract":1}'), "E_PRODUCT_MISSING")

    def test_caps_and_users(self):
        self.w.goinstall(extra_addrs=[V4B])
        r = self.call("caps")
        self.assertTrue(r["ok"])
        self.assertEqual(r["rc"], 0)
        c = result.caps(r["result"])
        self.assertEqual([a["addr"] for a in c["addrs"]], [nw.HOST, nw.ADDR6, V4B])
        self.assertEqual(c["products"]["goamnezia"]["caps"], ["key-user-add", "key-user-del"])
        name = "k-0123abcd-awg2-v4-" + tail(V4B)
        task = {"contract": 1, "users": [{"name": name, "family": 4, "addr": V4B}], "addr4": nw.HOST,
                "addr6": nw.ADDR6}
        r = self.call("user-add goamnezia", json.dumps(task).encode())
        self.assertTrue(r["ok"])
        ex = result.uadd(r["result"], task["users"])["exits"]
        self.assertEqual((ex[0]["name"], ex[0]["addr"], ex[0]["host"], ex[0]["existed"]), (name, V4B, V4B, False))
        key = ex[0]["key"]
        self.assertIn("Endpoint = %s:443" % V4B, key)
        r = self.call("user-del goamnezia", json.dumps({"contract": 1, "names": [name]}).encode())
        self.assertEqual(result.udel(r["result"], [name])["removed"], [name])
        j = self.journal()
        self.assertIn(b"caller=kaskad user-add goamnezia code=OK rc=0 result=OK", j)
        self.assertIn(b"caller=kaskad caps code=OK rc=0", j)
        for secret in (key.split("PrivateKey = ")[1].split("\n")[0], V4B):
            self.assertNotIn(secret.encode(), j)                 # neither the key nor the task
        with open(self.w.gi_calls) as f:
            env = [json.loads(x)["env"] for x in f if '"user-add"' in x]
        self.assertTrue(env)
        self.assertLessEqual(set(env[0]) - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE", "PWD", "SHLVL"},
                             {"PATH", "HOME", "LANG"})            # env -i: nothing of the caller

    def test_words_and_stdin(self):
        self.w.goinstall()
        for cmd in ("user-add", "user-add goamnezia x", "user-add goAmnezia", "user-add ../x", "user-del 7f3a9c21d4e85b60",
                    "caps x"):
            self.assertEqual(self.code(cmd, b"{}"), "E_BAD_REQUEST", cmd)
        self.assertEqual(self.code("user-add goamnezia", b"not json"), "E_BAD_REQUEST")
        self.assertEqual(self.code("user-add goamnezia", b"[1]"), "E_BAD_REQUEST")
        self.assertEqual(self.code("user-add goamnezia", b"{" + b" " * agent.USER_STDIN_MAX + b"}"), "E_BAD_REQUEST")

    def test_old_policy_refuses(self):
        """A node of 1.0.0: its policy has no new action — E_NOT_ALLOWED (Kaskad: «добавьте ноду заново»)."""
        old = [a for a in agent.ACTIONS if a not in ("caps", "user-add", "user-del")]
        with open(self.R + agent.POLICY, "w") as f:
            json.dump({"contract": 1, "actions": old}, f)
        self.assertEqual(self.code("caps"), "E_NOT_ALLOWED")
        self.assertEqual(self.code("user-add goamnezia", b"{}"), "E_NOT_ALLOWED")

    def test_probe_says_what_can_be_taken(self):
        """Н-75: the probe (root, before Ш5) asks goInstaller ``--install-key caps`` — all fine, a product without the
        caps, goInstaller 1.3.1 (no caps), none at all (a product put by hand); a node without products is not asked."""
        def probe():
            info = result.info(self.call("probe", ssh=False, env={}))
            return info["caps"], flow.take_why(info, ["goamnezia"])
        self.assertEqual(probe(), (None, None))                              # nothing on the node: not asked
        self.w.goinstall()
        self.assertEqual(probe(), ({"goinstaller": "ok", "products": {"goamnezia": ["key-user-add", "key-user-del"]}},
                                   None))
        self.w.goinstall(installed={"goamnezia": {"version": "1.0.13", "mode": "lite", "caps": ["key-user-add"]}})
        self.assertEqual(probe()[1], ("E_CAPS_OLD", {"product": "goamnezia"}))
        self.w.goinstall(gi_old=True)
        self.assertEqual(probe(), ({"goinstaller": "old", "products": {}}, ("E_CAPS_OLD", {"product": "goinstaller"})))
        os.unlink(self.R + "/usr/local/bin/goinstall")
        os.makedirs(self.R + "/opt/goamnezia", exist_ok=True)                 # put by hand, no goInstaller
        open(self.R + "/opt/goamnezia/install.sh", "w").close()
        self.assertEqual(probe(), ({"goinstaller": "none", "products": {}}, ("E_CAPS_OLD", {"product": "goinstaller"})))
        self.assertIsNone(result.info(dict(self.call("probe", ssh=False, env={}), caps={"goinstaller": "x"}))["caps"])

    def test_policy_of_new_nodes(self):
        self.assertEqual(agent.AGENT_VERSION, "1.7.0")
        acts = json.loads(scripts.policy_json())["actions"]
        self.assertTrue({"caps", "user-add", "user-del", "docker-user-lock", "docker-user-restore", "protection",
                         "diagnostics", "journal-rotate", "swap-enable"} <= set(acts))


class Answers(unittest.TestCase):
    """result.caps / uadd / udel: what a node says is foreign input."""

    U = [{"name": "k-0123abcd-vless-v4", "family": 4, "addr": nw.HOST}]

    def exit_(self, **kw):
        e = {"name": "k-0123abcd-vless-v4", "kind": "vless", "profile": None, "line": None, "family": 4,
             "host": nw.HOST, "port": 443, "transport": "tcp", "format": "uri", "key": "vless://u@192.0.2.10:443#x",
             "addr": nw.HOST, "existed": False}
        e.update(kw)
        return e

    def test_uadd_shapes(self):
        ok = {"ok": True, "code": "OK", "message": "", "detail": {}, "exits": [self.exit_()], "contract": 1,
              "id": "govless", "changed": True}
        self.assertEqual(result.uadd(ok, self.U)["exits"][0]["addr"], nw.HOST)
        for bad in (dict(ok, exits=[self.exit_(host="192.0.2.99")]),            # host = addr (U1.2)
                    dict(ok, exits=[self.exit_(addr="192.0.2.99", host="192.0.2.99")]),   # not the address asked
                    dict(ok, exits=[self.exit_(name="k-0123abcd-vless-v6")]),
                    dict(ok, exits=[self.exit_(colour="red")]),
                    dict(ok, exits=[dict((k, v) for k, v in self.exit_().items() if k != "existed")]),
                    dict(ok, exits=[]), dict(ok, code="ok"), "x", None):
            self.assertIsNone(result.uadd(bad, self.U), bad)
        no = result.uadd({"ok": False, "code": "E_UNSUPPORTED", "message": "<b>x</b>",
                          "detail": {"product": "goamnezia", "what": "feature:addr6"}}, self.U)
        self.assertEqual((no["ok"], no["code"], no["detail"]["what"]), (False, "E_UNSUPPORTED", "feature:addr6"))

    def test_udel_and_caps(self):
        self.assertIsNone(result.udel({"ok": True, "code": "OK", "removed": ["k-x"], "missing": []}, ["k-y"]))
        self.assertEqual(result.udel({"ok": True, "code": "OK", "removed": [], "missing": ["k-y"]}, ["k-y"])["missing"],
                         ["k-y"])
        c = result.caps({"ok": True, "goinstaller": "1.3.2", "addrs": [
            {"family": 4, "addr": "10.0.0.1"}, {"family": 6, "addr": "2001:DB8::1"}, {"family": 4, "addr": nw.HOST},
            {"family": 4, "addr": nw.HOST}], "products": {"goamnezia": {"version": "1.0.14<b>", "mode": "lite",
                                                                         "caps": ["key-user-add", "$(id)"]},
                                                          "evil": {"caps": []}}})
        self.assertEqual(c["addrs"], [{"family": 4, "addr": nw.HOST}])     # private, not canonical, repeated — out
        self.assertEqual(list(c["products"]), ["goamnezia"])
        self.assertEqual(c["products"]["goamnezia"]["caps"], ["key-user-add"])
        self.assertNotIn("<", c["products"]["goamnezia"]["version"])

    def test_words_of_refusals(self):
        """U1.2: our words by ``what`` / ``field`` / ``reason``; the code stays the product's."""
        self.assertIn("второму IPv6", flow.text("E_UNSUPPORTED", {"product": "goamnezia", "what": "feature:addr6"}))
        self.assertIn("awg3", flow.text("E_UNSUPPORTED", {"product": "goamnezia", "what": "feature:profile-awg3"}))
        self.assertIn("IPv4", flow.text("E_UNSUPPORTED", {"product": "govless", "what": "feature:family6"}))
        self.assertIn("сетевых", flow.text("E_KEY_FIELD_VALUE", {"field": "addr"}))
        self.assertIn("выключен", flow.text("E_NOT_ALLOWED", {"reason": "disabled", "product": "goamnezia"}))
        self.assertIn("ключе установки", flow.text("E_KEY_FIELD_VALUE", {"path": "products[0].dns"}))
        self.assertIn("goInstaller", flow.text("E_CAPS_OLD", {"product": "goinstaller"}))


class UCase(FlowCase):

    def ready(self, families=(4,), **gi):
        """A node Kaskad installed (goAmnezia Pro), goInstaller 1.3.2 on it (the stub)."""
        res, ui = self.add(families=list(families))
        self.w.goinstall(**gi)
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        return n, ui

    def calls(self):
        return self.w.calls_text().count("\n")

    def new_host_key(self):
        """The system of the node reinstalled: another host key (the world of the stubs answers it)."""
        with open(self.w.world) as f:
            w = json.load(f)
        w["blob"] = self.w.blob[:-8] + "AAAAAAA="
        with open(self.w.world, "w") as f:
            json.dump(w, f)

    def seed(self, *exits):
        """The users of the installation in the product (the stub knows only the ones ``user-add`` made)."""
        st = self.w.users()
        for e in exits:
            st.setdefault(manage.PRODUCT_OF[e["kind"]], {})[e["name"]] = {"family": e["family"], "addr": nw.HOST}
        with open(self.w.R + "/.gi-users.json", "w") as f:
            json.dump(st, f)


class ExitAdd(UCase):

    def test_more_exits_v6_and_second_v4(self):
        n, ui = self.ready(extra_addrs=[V4B])                # installed with awg3 (owner 17.11): its exits are awg3
        i8 = n["iid"][:8]
        r6 = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)                # the main IPv6: no tail
        self.assertEqual((r6["exit"]["name"], r6["exit"]["addr"], r6["existed"]), ("k-%s-awg3-v6" % i8, nw.ADDR6, False))
        r4 = manage.exit_add(n["id"], "goamnezia", V4B)                     # another IPv4: the tail of its hash
        self.assertEqual(r4["exit"]["name"], "k-%s-awg3-v4-%s" % (i8, tail(V4B)))
        self.assertTrue(r4["exit"]["id"] and r4["legs"])
        self.assertIn("Endpoint = %s:443" % V4B, self.w.hooks.added[-1][0])
        n = self.node(n["id"])
        self.assertEqual([(e["name"][-7:], e.get("addr")) for e in n["exits"]][1:],
                         [("awg3-v6", nw.ADDR6), ("v4-" + tail(V4B), V4B)])
        self.assertEqual(sorted(self.w.users()["goamnezia"]), sorted(["k-%s-awg3-v6" % i8,
                                                                      "k-%s-awg3-v4-%s" % (i8, tail(V4B))]))
        pub = flow.public(n)
        self.assertEqual(pub["exits"][2]["addr"], V4B)
        self.assertNotIn("PrivateKey", json.dumps(pub))
        self.assertNoSecrets(ui)

    def test_a_profile_is_chosen(self):
        """Н-92: a node with 3.1 and 2.0 — «Добавить выход» gives the profile asked, named by it; the other profile on the
        same address is another exit; the same one again — said before the node; a profile the node has not on — the
        product's refusal by its words; goVLESS has no profile; a profile stays in the choice when its exits are gone."""
        res, _ui = self.add(families=[4], ga_profiles=[{"profile": "awg3", "line": "3.1", "port": 443, "preset": "default"},
                                                       {"profile": "awg2", "line": "2.0", "port": 4493, "preset": "default"}])
        self.w.goinstall(profiles=["awg3", "awg2"], extra_addrs=[V4B])
        n = self.node(res["node"])
        i8 = n["iid"][:8]
        self.assertEqual(manage.profiles_of(n), ["awg3", "awg2"])           # of the installation (its exits)
        self.assertEqual(manage.default_profile(n, "goamnezia"), "awg3")
        r3 = manage.exit_add(n["id"], "goamnezia", V4B, "awg3")
        r2 = manage.exit_add(n["id"], "goamnezia", V4B, "awg2")
        self.assertEqual([(r["exit"]["name"], r["exit"]["profile"]) for r in (r3, r2)],
                         [("k-%s-awg3-v4-%s" % (i8, tail(V4B)), "awg3"), ("k-%s-awg2-v4-%s" % (i8, tail(V4B)), "awg2")])
        self.assertIn("k-%s-awg2-v4-%s" % (i8, tail(V4B)), self.w.users()["goamnezia"])
        before = self.calls()
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", V4B, "awg3")
        self.assertEqual(cm.exception.ncode, "E_EXIT_PRESENT")
        self.assertEqual(self.calls(), before)                              # not one ssh
        with self.assertRaises(KaskadError):
            manage.exit_add(n["id"], "govless", V4B, "awg3")
        with self.assertRaises(KaskadError):
            manage.exit_add(n["id"], "goamnezia", V4B, "awg9")
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.HOST, "awg1")        # 1.5 is not on at the node
        self.assertEqual((cm.exception.ncode, cm.exception.detail["what"]), ("E_UNSUPPORTED", "feature:profile-awg1"))
        self.assertIn("Профиль awg1 у goAmnezia Pro на ноде выключен", str(cm.exception))
        with mock.patch("kaskad.gw.ops.exit_del"):                          # the 3.1 exits gone: 3.1 stays a choice
            for e in [x for x in self.node(n["id"])["exits"] if manage._profile_of(x) == "awg3"]:
                manage.exit_del(n["id"], e["name"])
        n = self.node(n["id"])
        self.assertEqual([manage._profile_of(e) for e in n["exits"]], ["awg2", "awg2"])
        self.assertEqual(manage.profiles_of(n), ["awg3", "awg2"])

    def test_the_same_address_twice_is_said_before_the_node(self):
        n, _ui = self.ready()
        before = self.calls()
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.HOST)                  # the exit of the installation is there
        self.assertEqual(cm.exception.ncode, "E_EXIT_PRESENT")
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", "10.1.2.3")
        self.assertEqual(cm.exception.ncode, "E_ADDR_NOT_NODE")
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "govless", nw.ADDR6)                   # no goVLESS on this node
        self.assertEqual(cm.exception.ncode, "E_PRODUCT_MISSING")
        self.assertEqual(self.calls(), before)                              # not one ssh
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", "192.0.2.99")             # public, but not of this node (caps)
        self.assertEqual(cm.exception.ncode, "E_ADDR_NOT_NODE")
        self.assertEqual(self.w.users(), {})

    def test_second_ipv6_without_docker_28(self):
        n, _ui = self.ready(families=(4, 6), extra_addrs=[V6B], docker_old=True)
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", V6B)
        self.assertEqual((cm.exception.ncode, cm.exception.detail["what"]), ("E_UNSUPPORTED", "feature:addr6"))
        self.assertIn("второму IPv6 недоступен — выберите основной адрес", str(cm.exception))
        self.assertEqual(len(self.node(n["id"])["exits"]), 2)

    def test_old_goinstaller_and_product(self):
        n, _ui = self.ready(gi_old=True)
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertEqual(cm.exception.ncode, "E_CAPS_OLD")
        # Н-75: the way out that exists — goInstaller of the branch test, not «обновите на ноде: goinstall»
        self.assertIn("goInstaller, который умеет выдавать выходы, — поставьте или обновите его (ветка test)",
                      str(cm.exception))
        self.w.goinstall(gi_old=False, installed={"goamnezia": {"version": "1.0.13", "mode": "lite", "caps": []}})
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertEqual(cm.exception.ncode, "E_CAPS_OLD")
        self.assertEqual(str(cm.exception), "goAmnezia Pro на ноде не сообщает, что умеет выдавать выходы — обновите "
                                            "его через goInstaller (ветка test).")

    def test_a_refusal_of_the_product_is_not_an_installation(self):
        """Н-75 (stand: «goVLESS не поставился. Шаг продукта: user-add.»): a refusal of «Добавить выход» / «Удалить
        выход» says what was asked — «не выдал выход» / «не удалил пользователя выхода»; an installation keeps its words."""
        n, _ui = self.ready(uadd="E_INSTALL_FAILED", detail={"step": "user-add"})
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertEqual((cm.exception.ncode, cm.exception.detail["op"]), ("E_INSTALL_FAILED", "user-add"))
        self.assertEqual(str(cm.exception), "goAmnezia Pro не выдал выход.")
        self.w.goinstall(uadd=None, udel="E_INSTALL_FAILED", detail={"step": "x-ui"})
        with mock.patch("kaskad.gw.ops.exit_del"):
            with self.assertRaises(flow.NodeError) as cm:
                manage.exit_del(n["id"], n["exits"][0]["name"])
        self.assertEqual(str(cm.exception), "goAmnezia Pro не удалил пользователя выхода. Шаг продукта: x-ui.")
        self.assertEqual(flow.text("E_INSTALL_FAILED", {"product": "govless", "step": "x-ui"}),
                         "goVLESS не поставился. Шаг продукта: x-ui.")
        self.assertEqual(flow.text("E_TIMEOUT", {"product": "goinstaller", "op": "user-add"}),
                         "goInstaller не ответил вовремя — повторите позже.")
        self.assertEqual(flow.text("E_UNSUPPORTED", {"product": "goamnezia", "what": "feature:addr6", "op": "user-add"}),
                         flow.text("E_UNSUPPORTED", {"product": "goamnezia", "what": "feature:addr6"}))   # its own first
        with i18n_lang("en"):
            self.assertEqual(flow.text("E_INSTALL_FAILED", {"product": "govless", "step": "user-add", "op": "user-add"}),
                             "goVLESS didn’t give the exit.")

    def test_node_of_mediator_1_0_0(self):
        n, _ui = self.ready()
        old = [a for a in agent.ACTIONS if a not in ("caps", "user-add", "user-del")]
        with open(self.w.R + agent.POLICY, "w") as f:
            json.dump({"contract": 1, "actions": old}, f)
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertEqual(cm.exception.ncode, "E_NODE_OLD")
        self.assertIn("добавьте её заново", str(cm.exception))

    def test_lost_answer_gives_the_same_key(self):
        """A name is made of the request: the exit removed «только из Kaskad» and given again — ``existed``, the same
        key, no second user on the node."""
        n, _ui = self.ready()
        first = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        key1 = self.w.hooks.added[-1][0]
        with mock.patch("kaskad.gw.ops.exit_del"):
            manage.exit_del(n["id"], first["exit"]["name"], local=True)
        again = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertTrue(again["existed"])
        self.assertEqual(self.w.hooks.added[-1][0], key1)
        self.assertEqual(list(self.w.users()["goamnezia"]), [first["exit"]["name"]])

    def test_pool_refused_the_key(self):
        n, ui = self.ready()
        self.w.hooks.fail_add = True
        with self.assertRaises(flow.NodeError) as cm:
            manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertEqual(cm.exception.ncode, "E_EXIT_ADD")
        self.assertEqual(len(self.node(n["id"])["exits"]), 1)              # not recorded; the name gives it again
        self.assertNoSecrets(ui)

    def test_the_record_names_the_exit_before_the_pool(self):
        """Н-104 (круг 14): «Добавить выход» — the node's record knows the exit's coming id while its line goes into the
        pool (the owners of the pool name the node at ``exit_add``), and the final record keeps the pool's id."""
        n, _ui = self.ready()
        seen, real = [], self.w.hooks.exit_add

        def spy(text, group):
            want = self.w.hooks.coming(text)[0]
            seen.append((want, store.owners().get(want)))
            return real(text, group)
        with mock.patch.object(self.w.hooks, "exit_add", spy):
            r = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        self.assertEqual(seen, [(r["exit"]["id"], {"kind": "node", "id": n["id"]})])
        self.assertEqual([e["id"] for e in self.node(n["id"])["exits"]][-1], r["exit"]["id"])

    def test_one_action_at_a_time(self):
        n, _ui = self.ready()
        with store.node_op(n["id"], manage._busy):
            with self.assertRaises(ConflictError):
                manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        store.update_node(n["id"], state="installing")
        with self.assertRaises(ConflictError):
            manage.exit_add(n["id"], "goamnezia", nw.ADDR6)


class ExitDel(UCase):

    def test_delete_one_exit(self):
        n, _ui = self.ready(families=(4, 6))
        e = n["exits"][1]
        self.seed(e)
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            r = manage.exit_del(n["id"], e["name"])
        self.assertEqual(r["on_node"], "removed")
        self.assertEqual(dl.call_args[0][1], e["id"])
        self.assertEqual([x["name"] for x in self.node(n["id"])["exits"]], [n["exits"][0]["name"]])
        with mock.patch("kaskad.gw.ops.exit_del"):
            r = manage.exit_del(n["id"], "1")                               # by its number; the product has it not
        self.assertEqual(r["on_node"], "missing")
        self.assertEqual(self.node(n["id"])["exits"], [])

    def test_unreachable_then_local(self):
        n, _ui = self.ready()
        self.w.set_plan({"user-del": {"before": 99}})
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            with self.assertRaises(flow.NodeError) as cm:
                manage.exit_del(n["id"], n["exits"][0]["name"])
            self.assertEqual(cm.exception.ncode, "E_SSH_CONNECT")
            self.assertEqual(dl.call_count, 0)                              # nothing changed: the person is asked
            self.assertEqual(len(self.node(n["id"])["exits"]), 1)
            r = manage.exit_del(n["id"], n["exits"][0]["name"], local=True)
        self.assertEqual((r["on_node"], dl.call_count), ("kept", 1))

    def test_product_refuses(self):
        n, _ui = self.ready(udel="E_NOT_ALLOWED", detail={"reason": "disabled"})
        with mock.patch("kaskad.gw.ops.exit_del"):
            with self.assertRaises(flow.NodeError) as cm:
                manage.exit_del(n["id"], n["exits"][0]["name"])
        self.assertIn("выключен", str(cm.exception))

    def test_rev_checked_before_the_node(self):
        n, _ui = self.ready()
        from kaskad.gw import policy_ops
        with mock.patch("kaskad.gw.ops.exit_del", side_effect=policy_ops.gone("exit", "e-x")):
            with self.assertRaises(KaskadError):
                manage.exit_del(n["id"], n["exits"][0]["name"], rev=7)
        self.assertNotIn("user-del", self.w.calls_text())


class DeleteNode(UCase):

    def test_out_of_kaskad_takes_our_users_off(self):
        n, _ui = self.ready(families=(4, 6))
        self.seed(*n["exits"])
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            out = flow.delete(n["id"])
        self.assertEqual(dl.call_count, 2)
        self.assertIsNone(out["manual"])
        self.assertEqual(self.w.users()["goamnezia"], {})
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])
        self.assertEqual(store.load()["nodes"], [])

    def test_keep_exits_keeps_the_users(self):
        n, _ui = self.ready()
        extra = manage.exit_add(n["id"], "goamnezia", nw.ADDR6)
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            flow.delete(n["id"], keep_exits=True)
        self.assertEqual(dl.call_count, 0)
        self.assertIn(extra["exit"]["name"], self.w.users()["goamnezia"])

    def test_purge(self):
        n, _ui = self.ready()
        with mock.patch("kaskad.gw.ops.exit_del") as dl:
            out = flow.delete(n["id"], purge=True)
        self.assertTrue(out["purging"])
        self.assertEqual(dl.call_count, 1)
        self.assertEqual(store.load()["nodes"], [])                         # rolled back, unenrolled, gone
        with open(self.w.gi_calls) as f:
            self.assertIn('"rollback"', f.read())
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])

    def test_the_record_says_deleting_while_the_exits_go(self):
        """Н-110 (круг 14): from the start of «Убрать из Kaskad» and «Удалить всё с ноды» the record of the node says it is
        being deleted (every tab of the panel: ``deleting`` of its row), before the first exit goes; the mark goes with
        the record, or with «purging» written."""
        self.assert_marked(purge=False)

    def test_the_record_says_deleting_while_the_exits_go_purge(self):
        self.assert_marked(purge=True)

    def assert_marked(self, purge):
        from kaskad.panel import nodes as pnodes
        n, _ui = self.ready()
        self.seed(*n["exits"])
        seen = []

        def spy(r, eid):
            m = store.get(store.load(), n["id"])
            seen.append((flow.deleting(m), pnodes._row(m)["deleting"]))
        with mock.patch("kaskad.gw.ops.exit_del", side_effect=spy):
            flow.delete(n["id"], purge=purge)
        self.assertEqual(seen, [(True, True)])
        self.assertIsNone(store.get(store.load(), n["id"]))

    def test_a_failed_deletion_leaves_no_mark(self):
        """Н-110: the deletion fails half way (anything, not only a refusal of the pool) — the record stays, never
        «удаляется» after it; a busy node (another action going) is not marked at all."""
        from kaskad.panel import nodes as pnodes
        n, _ui = self.ready()
        with mock.patch("kaskad.gw.ops.exit_del", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                flow.delete(n["id"])
        m = store.get(store.load(), n["id"])
        self.assertIsNotNone(m)
        self.assertFalse(flow.deleting(m))
        self.assertIs(pnodes._row(m)["deleting"], False)
        with store.node_op(n["id"], manage._busy):
            with self.assertRaises(ConflictError):
                flow.delete(n["id"])
            self.assertFalse(flow.deleting(store.get(store.load(), n["id"])))

    def test_a_mark_of_a_process_gone_is_not_believed(self):
        """Н-110: a process killed hard (SIGKILL, a reboot) leaves the mark — not «удаляется» for ever: the process of the
        mark is gone, or the mark is older than DELETING_TTL; a record of an older Kaskad (no mark) — not deleting."""
        import subprocess
        import sys
        import time as _t
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        now = int(_t.time())
        self.assertTrue(flow.deleting({"deleting": {"pid": os.getpid(), "at": now}}))
        for d in ({"pid": p.pid, "at": now}, {"pid": os.getpid(), "at": now - flow.DELETING_TTL - 1},
                  {"pid": os.getpid(), "at": now + 600}, {"pid": True, "at": now}, {"pid": 0, "at": now},
                  {"pid": str(os.getpid()), "at": now}, None, "yes"):
            self.assertFalse(flow.deleting({"deleting": d}), d)
        self.assertFalse(flow.deleting({"id": "n-0123abcd", "state": "ready"}))

    def test_purge_says_what_went_and_what_stayed(self):
        """Н-78: «Удалить всё с ноды» removes nothing but the installation of Kaskad (shared packages may be someone
        else's) and says honestly at the end what went and what stayed on the node — W_LEFT, briefly."""
        kept = ["pkg:docker.io", "pkg:containerd", "pkg:runc", "pkg:nginx", "pkg:certbot", "pkg:sqlite3", "pkg:socat",
                "pkg:qrencode", "img:amnezia-awg2", "dir:/opt/go-installer/install-key/x", "odd thing"]
        n, _ui = self.ready(kept=kept)
        self.w.docker({"amnezia-awg2": {"tags": ["latest"], "used": True}})      # Н-122: a container still uses it
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(n["id"], purge=True)
        self.assertEqual(store.load()["nodes"], [])
        note = store.purged(n["id"])
        said = kept[:8] + ["image-used:amnezia-awg2"] + kept[9:]             # the image stayed — and why
        self.assertEqual((note["host"], note["products"], note["kept"]), (nw.HOST, ["goamnezia"], said))
        self.assertEqual(flow.purge_lines(note), [
            "С ноды %s удалено: goAmnezia Pro со всеми пользователями, пользователь kaskad и посредник goKaskad K-3." % nw.HOST,
            "На ноде осталось то, чем могут пользоваться и другие программы, — goKaskad K-3 это не трогает; удалите сами, "
            "если не нужно: пакеты docker.io, containerd, runc, nginx, certbot, sqlite3 и ещё 2 пакета, а также папки "
            "/opt/go-installer/install-key/x; odd thing.",
            "Образы Docker этой установки goKaskad K-3 удалить не смог — удалите сами, если не нужны: amnezia-awg2 (заняты "
            "контейнером на ноде)."])
        self.assertEqual(store.purged("n-00000000"), None)
        self.assertTrue(flow.kept_short(["pkg:%d" % i for i in range(32)]).endswith("и ещё не меньше 26 пакетов"))
        self.assertEqual(flow.purge_lines(dict(note, kept=[]))[1], "Об оставшемся на ноде goInstaller не сообщил.")
        store.note_purged(dict(note, id="n-11111111"))                       # the notes of other nodes stay, ≤ 8
        for i in range(store.PURGED_MAX + 2):
            store.note_purged(dict(note, id="n-2222%04d" % i))
        self.assertEqual(len(store.purged()), store.PURGED_MAX)
        self.assertIsNone(store.purged(n["id"]))

    def test_purge_left_is_stuck_then_retried(self):
        n, _ui = self.ready()
        self.w.goinstall(rollback="left")
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(n["id"], purge=True)
        m = self.node(n["id"])
        self.assertEqual((m["state"], m["code"]), ("stuck", "E_ROLLBACK_FAILED"))
        self.assertEqual(m["exits"], [])
        self.w.goinstall(rollback="ok")
        self.assertEqual(flow.retry(n["id"])["state"], "purged")
        self.assertEqual(store.load()["nodes"], [])

    def test_purge_refused_for_a_taken_node(self):
        store_n, _ui = self.ready()
        store.update_node(store_n["id"], installed_by_kaskad=False)
        with self.assertRaises(KaskadError) as cm:
            flow.delete(store_n["id"], purge=True)
        self.assertIn("ставил goKaskad K-3", str(cm.exception))

    def test_changed_host_key_named(self):
        """Н-67: the OS of the node reinstalled — the deletion says the key changed, not «уберите вход руками»."""
        n, _ui = self.ready()
        self.new_host_key()
        with mock.patch("kaskad.gw.ops.exit_del"):
            out = flow.delete(n["id"])
        self.assertIn("Ключ сервера ноды сменился", out["manual"])
        self.assertNotIn("userdel", out["manual"])

    def test_unreachable_named(self):
        n, _ui = self.ready()
        self.w.set_plan({"user-del": {"before": 99}, "unenroll": {"before": 99}})
        with mock.patch("kaskad.gw.ops.exit_del"):
            out = flow.delete(n["id"])
        self.assertIn("не ответила по SSH", out["manual"])
        self.assertIn(n["exits"][0]["name"], out["manual"])               # its users stay in the product: named

    def test_auth_refused_named(self):
        n, _ui = self.ready()
        open(self.w.R + "/home/kaskad/.ssh/authorized_keys", "w").close()
        with mock.patch("kaskad.gw.ops.exit_del"):
            out = flow.delete(n["id"])
        self.assertIn("не приняла ключ goKaskad K-3", out["manual"])
        self.assertIn("userdel -r kaskad", out["manual"])


class Pinned(UCase):

    def test_people_named_before_the_answer(self):
        """Н-66: who goes through the exits of the node — said in the question of ``del``."""
        st = {"gateway": {"users": [{"id": "u1", "name": "r10u", "route": {"via": "exit:e-0000000001"}},
                                    {"id": "u2", "name": "other", "route": {"via": "exit:e-0000000009"}}],
                          "devices": [{"id": "d1", "name": "phone", "route": {"via": "exit:e-0000000001"}}],
                          "routes": {"default": {"via": "group:main"}}}}
        with mock.patch("kaskad.state.exists", return_value=True), mock.patch("kaskad.state.load", return_value=st):
            p = manage.pinned(["e-0000000001"])
        self.assertEqual(p, {"default": False, "users": ["r10u"], "devices": ["phone"]})
        words = manage.pinned_text(p)
        self.assertIn("r10u", words)
        self.assertIn("без интернета", words)
        # Н-76: the case of the words — «в маршруте: пользователя r10u», many — «пользователей …»
        self.assertTrue(words.startswith("Выходы ноды выбраны в маршруте: пользователя r10u; устройства phone. "), words)
        self.assertIn("в маршруте: пользователей a, b. ",
                      manage.pinned_text({"default": False, "users": ["a", "b"], "devices": []}))
        self.assertEqual(manage.pinned_text(manage.pinned([])), "")


class TakeExisting(UCase):

    def test_take_the_exits_of_a_product_put_by_hand(self):
        """U2: goAmnezia Pro put without Kaskad — Ш5 only, caps, user-add: no package, no installation."""
        self.w.goinstall()
        res, ui = self.add(families=[4, 6], take=True)
        n = self.node(res["node"])
        self.assertTrue(res["taken"])
        self.assertEqual((n["state"], n["installed_by_kaskad"], n["enrolled"]), ("ready", False, True))
        # Н-92: the profile in the name, as the installation and «Добавить выход» name it (was «awg»)
        self.assertEqual([e["name"] for e in n["exits"]], ["k-%s-awg2-v4" % res["iid"][:8], "k-%s-awg2-v6" % res["iid"][:8]])
        self.assertEqual(self.w.systemd_runs(), [])                          # nothing installed
        self.assertNotIn("pkg-begin", self.w.calls_text())
        self.assertEqual(len(self.w.hooks.added), 2)
        self.assertNoSecrets(ui)
        self.assertEqual(self.w.leftovers(), [p for p in ("/usr/local/sbin/kaskad-node", "/etc/kaskad-node",
                                                          "/etc/sudoers.d/kaskad-node", "/home/kaskad",
                                                          "/var/lib/kaskad-node", "/.user-kaskad")
                                              if os.path.lexists(self.w.R + p)])
        self.assertNotIn("/root/.ssh/authorized_keys:kaskad-setup", self.w.leftovers())
        # «Удалить всё с ноды» — not for it: Kaskad did not put the product
        with self.assertRaises(KaskadError):
            flow.delete(n["id"], purge=True)

    def test_take_every_profile_switched_on(self):
        """Н-92: goAmnezia Pro with 3.1 and 2.0 on (its installer's default) — both taken, named by their profile; the
        profile that is off (1.5) is not said; the words name the profiles; the record knows them (the choice of
        «Добавить выход»)."""
        self.w.goinstall(profiles=["awg3", "awg2"])
        res, ui = self.add(families=[4, 6], take=True)
        n = self.node(res["node"])
        i8 = res["iid"][:8]
        self.assertEqual([(e["name"], e["profile"]) for e in n["exits"]],
                         [("k-%s-awg3-v4" % i8, "awg3"), ("k-%s-awg3-v6" % i8, "awg3"),
                          ("k-%s-awg2-v4" % i8, "awg2"), ("k-%s-awg2-v6" % i8, "awg2")])
        self.assertEqual(len(self.w.hooks.added), 4)
        self.assertEqual(sorted(self.w.users()["goamnezia"]), sorted(e["name"] for e in n["exits"]))
        self.assertIn("Выходы взяты с продукта на ноде: 4.", ui.said)
        self.assertIn("Профили goAmnezia Pro: AmneziaWG 3.1, AmneziaWG 2.0.", ui.said)
        self.assertFalse(any("не взят" in x or "1.5" in x for x in ui.said), ui.said)
        self.assertEqual(manage.profiles_of(n), ["awg3", "awg2"])
        self.assertEqual(n["products"][0]["profiles"], ["awg3", "awg2"])
        self.assertNoSecrets(ui)

    def test_taken_exits_are_the_node_s_from_the_start(self):
        """Н-104 (круг 14): «Взять выходы» — while each key goes into the pool, the record of the node already names its
        coming id (no lone «не проверен» exit outside the node in «Все выходы»); a refusal of the pool keeps none."""
        self.w.goinstall(profiles=["awg3", "awg2"])
        seen, real = [], self.w.hooks.exit_add

        def spy(text, group):
            want = self.w.hooks.coming(text)[0]
            seen.append((store.owners().get(want) or {}).get("kind"))
            return real(text, group)
        with mock.patch.object(self.w.hooks, "exit_add", spy):
            res, _ui = self.add(families=[4, 6], take=True)
        self.assertEqual(seen, ["node"] * 4)
        self.assertEqual(len(self.node(res["node"])["exits"]), 4)

    def test_a_profile_that_cannot_be_taken_is_named(self):
        """Н-92: the product refuses one profile (its users are off) — the other is taken, the refused one is named with
        the reason; nothing of the refused profile stays in the product."""
        self.w.goinstall(profiles=["awg3", "awg2"], disabled=["awg3"])
        res, ui = self.add(families=[4], take=True)
        n = self.node(res["node"])
        self.assertEqual([e["name"] for e in n["exits"]], ["k-%s-awg2-v4" % res["iid"][:8]])
        skip = [x for x in ui.said if "не взят" in x]
        self.assertEqual(len(skip), 1, ui.said)
        self.assertTrue(skip[0].startswith("AmneziaWG 3.1 не взят: Этот выход выключен в goAmnezia Pro на ноде"), skip)
        self.assertEqual(list(self.w.users()["goamnezia"]), ["k-%s-awg2-v4" % res["iid"][:8]])
        self.assertEqual(manage.profiles_of(n), ["awg3", "awg2"])           # on at the node: still a choice

    def test_no_profile_taken_is_a_refusal_with_its_reason(self):
        """Н-92: not one profile can be taken — every profile was asked (one call each: 3.1, 2.0, 1.5), the refusal of
        the first refused one, nothing left on the node."""
        self.w.goinstall(profiles=["awg3", "awg2"], disabled=["awg3", "awg2"])
        with self.assertRaises(flow.NodeError) as cm:
            self.add(take=True)
        self.assertEqual((cm.exception.ncode, cm.exception.detail.get("reason")), ("E_NOT_ALLOWED", "disabled"))
        self.assertEqual(self.w.users().get("goamnezia") or {}, {})
        with open(self.w.gi_calls) as f:
            self.assertEqual(sum(1 for x in f if '"user-add"' in x), 3)

    def test_old_product_refused_and_nothing_left(self):
        """Н-75: the probe knows the product cannot give exits — refused before Ш5: the mediator never came to the
        node (its journal neither: the stand found /var/log/kaskad-node.log left after such a refusal)."""
        self.w.goinstall(installed={"goamnezia": {"version": "1.0.13", "mode": "lite", "caps": []}})
        with self.assertRaises(flow.NodeError) as cm:
            self.add(take=True)
        self.assertEqual(cm.exception.ncode, "E_CAPS_OLD")
        self.assertIn("не сообщает, что умеет выдавать выходы — обновите его через goInstaller (ветка test)",
                      str(cm.exception))
        self.assertEqual(self.w.leftovers(), [])
        self.assertFalse(os.path.exists(self.w.R + agent.LOG))              # Ш5 never began
        self.assertNotIn("kaskad-node", self.w.calls_text().replace("kaskad-node.", ""))
        self.assertEqual(self.w.users().get("goamnezia") or {}, {})
        self.assertEqual(self.node(store.load()["nodes"][0]["id"])["state"], "refused")

    def test_cannot_take_said_instead_of_the_question(self):
        """Н-75: the CLI without --take: the product stands and cannot give exits — the reason is said and the old
        refusal «уже стоит» comes; «Взять его выходы?» is not asked (the answer could not be kept)."""
        self.w.goinstall(installed={"goamnezia": {"version": "1.0.13", "mode": "lite", "caps": []}})
        ui = nw.ui(answers=[1])                                               # the host key only
        with self.assertRaises(flow.NodeError) as cm:
            flow.add(nw.opts(), ui)
        self.assertEqual(cm.exception.ncode, "E_PRODUCT_PRESENT")
        self.assertFalse(any("Взять его выходы" in q for q in ui.asked))
        self.assertTrue(any("не сообщает, что умеет выдавать выходы" in x for x in ui.said), ui.said)
        # review 3.3.7.23 (d): the refusal does not advise taking the exits it just said cannot be taken — the CLI's
        # words and the record's (the list of the panel and the wizard)
        self.assertEqual(cm.exception.detail.get("take"), "no")
        rec = flow.public(store.load()["nodes"][0])["text"]
        for words in (str(cm.exception), rec):
            self.assertNotIn("возьмите выходы", words)
            self.assertIn("взять его выходы нельзя", words)

    def test_removed_from_kaskad_then_added_again(self):
        """Н-65: «Убрать из Kaskad» leaves the product; «Добавить» the same node — the question «взять выходы»."""
        n, _ui = self.ready()
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(n["id"])
        self.w.fire_timers()
        ui = nw.ui(answers=[1, 2])                                            # the host key; «Отмена» — the refusal
        with self.assertRaises(flow.NodeError) as cm:
            flow.add(nw.opts(), ui)
        self.assertEqual(cm.exception.ncode, "E_PRODUCT_PRESENT")
        self.assertTrue(any("Взять его выходы" in q for q in ui.asked))
        res, _ui2 = self.add()                                                # «Взять выходы» (the first option)
        m = self.node(res["node"])
        self.assertEqual((m["state"], m["installed_by_kaskad"], len(m["exits"])), ("ready", False, 1))


class CheckAgain(UCase):
    """Н-64: «Проверить снова» of a node that works checks it: the legs, the way in, the product."""

    def test_ready_stays_ready(self):
        n, _ui = self.ready()
        m = flow.retry(n["id"])
        self.assertEqual((m["state"], m["code"], m.get("reach")), ("ready", None, None))
        self.assertIn("info", self.w.calls_text())

    def test_product_gone(self):
        n, _ui = self.ready()
        flow.HOOKS.alive = False
        self.w.goinstall(installed={})                                       # goAmnezia Pro taken off by hand
        m = flow.retry(n["id"])
        self.assertEqual((m["state"], m["code"]), ("leg_down", "E_PRODUCT_MISSING"))
        self.assertIn("На ноде нет goAmnezia Pro", flow.public(m)["text"])

    def test_node_unreachable_and_key_changed(self):
        n, _ui = self.ready()
        flow.HOOKS.alive = False
        self.w.set_plan({"info": {"before": 99}})
        m = flow.retry(n["id"])
        self.assertEqual((m["state"], m["code"]), ("leg_down", "E_SSH_CONNECT"))
        self.w.set_plan({})
        self.new_host_key()
        m = flow.retry(n["id"])
        self.assertEqual((m["state"], m["code"]), ("leg_down", "E_SSH_HOSTKEY"))

    def test_exits_work_way_in_refused(self):
        n, _ui = self.ready()
        open(self.w.R + "/home/kaskad/.ssh/authorized_keys", "w").close()
        m = flow.retry(n["id"])
        self.assertEqual((m["state"], m["reach"]), ("ready", "E_SSH_AUTH"))
        pub = flow.public(m)
        self.assertIn("не пустила", pub["reach_text"])

    def test_some_exits_down(self):
        n, _ui = self.ready(families=(4, 6))
        ids = [e["id"] for e in n["exits"]]
        flow.HOOKS.legs = lambda want: dict((i, i == ids[0]) for i in want)
        m = flow.retry(n["id"])
        self.assertEqual((m["state"], m["code"], m["detail"]), ("leg_down", "E_LEGS_SOME", {"down": 1, "total": 2}))
        self.assertIn("1 из 2", flow.public(m)["text"])

    def test_the_list_says_what_the_exits_do(self):
        n, _ui = self.ready(families=(4, 6))
        ids = [e["id"] for e in n["exits"]]
        snap = {"exits": {ids[0]: {"state": "off"}, ids[1]: {"state": "off"}}}
        self.assertEqual(flow.public(n, snap)["text"], "выходы не работают (0 из 2)")
        snap["exits"][ids[1]] = {"state": "ok"}
        self.assertEqual(flow.public(n, snap)["text"], "работают 1 из 2")
        self.assertEqual(flow.public(n, {"exits": {}})["text"], "работает")    # not measured yet — not a fault


if __name__ == "__main__":
    unittest.main()
