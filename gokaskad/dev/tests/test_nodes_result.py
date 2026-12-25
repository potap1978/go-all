"""The result of a node (SPEC-exit-node-install-key К9.1/К9.2, 3.5; §7.4 п. 3): a result with a foreign tag —
E_TAG_MISMATCH; a repeated result with the used tag makes no second node and no second exit; a result over 256 KiB or
not by the schema — E_RESULT_INVALID; control characters and HTML of ``message`` reach the screen and the SSH menu
cleaned. The stub of goInstaller of the offline tests gives exactly the shapes of the examples (К15)."""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from kaskad import i18n
from kaskad.gw.nodes import flow, kik, result, store
from tests import nodes_world as nw
from tests.helpers import RootCase

VECTORS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "nodes", "vectors.json")
PLACEHOLDERS = {"<текст>": "Готово.", "<версия>": "1.3.0", "<секрет>": "x"}


def vector(name):
    with open(VECTORS, encoding="utf-8") as f:
        return next(v for v in json.load(f)["vectors"] if v["name"] == name)


def filled(obj):
    """The result of an example with its placeholders as values (the secrets — of the right shape)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if v == "<секрет>" and k == "key":
                out[k] = None
            else:
                out[k] = filled(v)
        if "key" in out and out["key"] is None:
            out["key"] = ("[Interface]\nPrivateKey = x\n[Peer]\nEndpoint = 192.0.2.10:443\n" if obj.get("kind") == "awg"
                          else "vless://00000000-0000-4000-8000-000000000001@192.0.2.10:443?security=tls#x")
        if obj.get("kind") == "panel":
            out.update(url="https://vpn.example.com/p/", login="u", password="p")
        return out
    if isinstance(obj, list):
        return [filled(x) for x in obj]
    return PLACEHOLDERS.get(obj, obj) if isinstance(obj, str) else obj


def shape(obj):
    """The keys of every object in their order, the values replaced by their kind."""
    if isinstance(obj, dict):
        return [(k, shape(v)) for k, v in obj.items()]
    if isinstance(obj, list):
        return [shape(x) for x in obj[:1]]
    return type(obj).__name__ if obj is not None else None


class Schema(unittest.TestCase):

    def test_vless_pro_public_uri(self):
        domain = "vpn.example.net"
        for addr in ("192.0.2.10", "2001:db8::42"):
            host = "[" + addr + "]" if ":" in addr else addr
            key = "vless://00000000-0000-4000-8000-000000000001@" + host + ":443?security=tls&sni=" + domain
            leg = dict(host=addr, key=key, transport="tcp", port=443)
            self.assertTrue(result.pro_link_matches(leg, domain))
            self.assertTrue(result.pro_link_matches(dict(leg, key=key.replace(host, domain)), domain))
            for bad in (key.replace(":443?", ":444?"), key.replace(domain, "wrong.example.net"),
                        key.replace("tls", "none"), key + "&allowInsecure=1", key + "&sni=bad",
                        key.replace(host, "203.0.113.57"), key + "&type=grpc"):
                self.assertFalse(result.pro_link_matches(dict(leg, key=bad), domain))

    def test_examples_parse(self):
        for name in ("V1-min-ok", "V2-full-ok", "V3-unknown-field", "V4-unknown-version", "V5-port-busy",
                     "V6-bad-checksum", "V7-tag-expired", "V8-mem-low"):
            res = filled(vector(name)["result"])
            self.assertIs(result.parse(res), res, name)

    def test_stub_gives_the_shapes_of_the_examples(self):
        """The stub of goInstaller answers with the fields of the examples in their order (V1, V2, V5)."""
        with tempfile.TemporaryDirectory() as d:
            for name, sc in (("V1-min-ok", {"apply": "ok"}), ("V2-full-ok", {"apply": "ok"}),
                             ("V5-port-busy", {"apply": "refused:E_PORT_BUSY",
                                               "detail": {"product": "goamnezia", "proto": "udp", "port": 443,
                                                          "holder": "openvpn"}})):
                v = vector(name)
                with open(d + "/k", "w") as f:
                    f.write(v["key"])
                with open(d + "/sc.json", "w") as f:
                    json.dump(dict(sc, root=d), f)
                subprocess.run([sys.executable, nw.STUB_GI, d + "/sc.json", "--install-key", "apply", "--key-file",
                                d + "/k", "--pkg-dir", d, "--result-file", d + "/r.json", "--json"],
                               stdout=subprocess.DEVNULL, check=False)
                with open(d + "/r.json", encoding="utf-8") as f:
                    got = json.load(f)
                want = filled(v["result"])
                self.assertEqual(shape(got), shape(want), name)
                self.assertIs(result.parse(got), got)
                if v["result"]["status"] == "ok":
                    for gp, wp in zip(got["products"], v["result"]["products"]):
                        self.assertEqual([(e["name"], e["family"], e["host"], e["port"]) for e in gp["exits"]],
                                         [(e["name"], e["family"], e["host"], e["port"]) for e in wp["exits"]], name)
                        self.assertEqual(gp["ports"], wp["ports"], name)
                    self.assertIsNone(result.match(got, kik.check(v["key"])[0]), name)

    def test_not_by_the_schema(self):
        good = filled(vector("V2-full-ok")["result"])
        changes = [lambda r: r.update(extra=1), lambda r: r.pop("warnings"), lambda r: r.update(contract=2),
                   lambda r: r.update(status="fine"), lambda r: r.update(changed="yes"),
                   lambda r: r["bind"].update(tag="x"), lambda r: r["node"].update(extra=1),
                   lambda r: r["shield"]["allow"].append("0.0.0.0/0"),
                   lambda r: r["products"][0]["exits"][0].update(kind="ssh"),
                   lambda r: r["products"][0]["exits"][0].update(key="no conf"),
                   lambda r: r["products"][0]["exits"][0].update(port=0),
                   lambda r: r["products"][0]["ports"][0].update(note="a b"),
                   lambda r: r["products"][1]["access"][0].update(url="a\nb"),
                   lambda r: r["products"][0]["detail"].update({"x": {"y": 1}}),
                   lambda r: r["products"].append(copy.deepcopy(r["products"][0]))]
        for i, ch in enumerate(changes):
            r = copy.deepcopy(good)
            ch(r)
            with self.assertRaises(result.ResultError, msg=i) as cm:
                result.parse(r)
            self.assertEqual(cm.exception.code, "E_RESULT_INVALID")
        for bad in (None, [], "ok", 1):
            with self.assertRaises(result.ResultError):
                result.parse(bad)

    def test_over_256_kib(self):
        r = filled(vector("V1-min-ok")["result"])
        r["products"][0]["exits"][0]["key"] = "[Interface]\n[Peer]\n" + "#" * 16000
        result.parse(r)
        r["warnings"] = [{"code": "W", "message": "m" * 2000, "detail": {}}] * 32
        r["products"][0]["warnings"] = [{"code": "W", "message": "m" * 2000, "detail": {"a": "b" * 300}}] * 32
        r["message"] = "x" * 2000
        size = len(json.dumps(r, ensure_ascii=False).encode())
        self.assertLess(size, result.RESULT_MAX)
        result.parse(r)
        with self.assertRaises(result.ResultError):
            result.parse(r, size=result.RESULT_MAX + 1)
        r["products"][0]["exits"] = [dict(r["products"][0]["exits"][0], name="n%d" % i) for i in range(10)]
        for e in r["products"][0]["exits"]:
            e["key"] = "[Interface]\n[Peer]\n" + "#" * 16000
        r["products"][0]["users"] = None
        r["products"][0].pop("users")
        self.assertGreater(len(json.dumps(r, ensure_ascii=False).encode()), result.RESULT_MAX)
        with self.assertRaises(result.ResultError) as cm:
            result.parse(r)
        self.assertEqual(cm.exception.code, "E_RESULT_INVALID")


class FakeSess(object):
    """A session to a node whose mediator answers install-result with ``doc`` (and records the calls)."""

    def __init__(self, res, raw=None):
        self.res, self.raw, self.calls = res, raw, []

    def call(self, words, stdin=b"", timeout=60, tries=None):
        self.calls.append(words[0])
        if self.raw is not None:
            return 0, self.raw
        if words[0] == "install-result":
            return 0, (json.dumps({"ok": True, "code": "OK", "message": "", "result": self.res}) + "\n").encode()
        return 0, b'{"ok": true, "code": "OK", "message": ""}\n'

    def close(self):
        pass


IID = "7f3a9c21d4e85b60"


class TaskCase(RootCase):
    """A node «installing» with a task of a real key (the stub's result of it on demand)."""

    def setUp(self):
        super().setUp()
        self.base = tempfile.mkdtemp(prefix="kn-")
        self.addCleanup(__import__("shutil").rmtree, self.base, True)
        self.w = nw.NodeWorld(self.base)
        self.key, _d, _m = self.w.package(IID, products=[nw.ga(IID, families=(4, 6))], tag="ab" * 16)
        self.nid = flow.new_nid()
        store.add_node({"id": self.nid, "host": nw.HOST, "port": 22, "state": "installing", "iid": IID,
                        "exits": [], "products": []})
        with store.locked():
            store.save_task({"schema": 1, "iid": IID, "nid": self.nid, "key": self.key, "tag": "ab" * 16,
                             "step": "bind", "exits": [], "group": None, "tag_used": False})
        self.hooks = nw.FakeHooks()
        p = mock.patch.object(flow, "HOOKS", self.hooks)
        p.start()
        self.addCleanup(p.stop)

    def node_result(self, **kw):
        """The result the stub gives for this key."""
        with open(self.base + "/k", "w") as f:
            f.write(self.key)
        with open(self.base + "/sc.json", "w") as f:
            json.dump(dict({"apply": "ok", "root": self.base}, **kw), f)
        subprocess.run([sys.executable, nw.STUB_GI, self.base + "/sc.json", "--install-key", "apply", "--key-file",
                        self.base + "/k", "--pkg-dir", self.base, "--result-file", self.base + "/r.json", "--json"],
                       stdout=subprocess.DEVNULL, check=True)
        with open(self.base + "/r.json", encoding="utf-8") as f:
            return json.load(f)


class Bind(TaskCase):

    def test_foreign_tag(self):
        res = self.node_result()
        res["bind"]["tag"] = "cd" * 16
        with self.assertRaises(flow.NodeError) as cm:
            flow.bind(FakeSess(res), store.load_task(IID))
        self.assertEqual(cm.exception.ncode, "E_TAG_MISMATCH")
        self.assertFalse(store.load_task(IID)["tag_used"])
        res = self.node_result()
        res["iid"] = "0123456789abcdef"
        with self.assertRaises(flow.NodeError) as cm:
            flow.bind(FakeSess(res), store.load_task(IID))
        self.assertEqual(cm.exception.ncode, "E_TAG_MISMATCH")

    def test_used_tag_makes_nothing_new(self):
        res = self.node_result()
        got, new = flow.bind(FakeSess(res), store.load_task(IID))
        self.assertTrue(new)
        self.assertTrue(store.load_task(IID)["tag_used"])
        ex = flow.add_exits(got, store.load_task(IID))
        self.assertEqual(len(ex), 2)
        # the same result again (a retry, or a replay of the node): accepted as known, nothing new
        got2, new2 = flow.bind(FakeSess(self.node_result(replayed=True)), store.load_task(IID))
        self.assertFalse(new2)
        ex2 = flow.add_exits(got2, store.load_task(IID))
        self.assertEqual(ex2, ex)
        self.assertEqual(len(self.hooks.added), 2)                     # no second exit
        self.assertEqual(len(store.load()["nodes"]), 1)                # no second node

    def test_result_not_of_the_key(self):
        res = self.node_result()
        res["products"][0]["exits"][1]["host"] = "192.0.2.99"
        with self.assertRaises(flow.NodeError) as cm:
            flow.bind(FakeSess(res), store.load_task(IID))
        self.assertEqual(cm.exception.ncode, "E_RESULT_INVALID")

    def test_broken_answers(self):
        for raw in (b"", b"not json\n", b"[1]\n", b'{"ok": "yes", "code": "OK"}\n', b"\xff\xfe\n"):
            with self.assertRaises(flow.NodeError) as cm:
                flow.bind(FakeSess(None, raw=raw), store.load_task(IID))
            self.assertEqual(cm.exception.ncode, "E_RESULT_INVALID", raw)
        big = self.node_result()
        big["products"][0]["exits"] = [dict(big["products"][0]["exits"][0], name="n%d" % i,
                                            key="[Interface]\n[Peer]\n" + "#" * 16000) for i in range(10)]
        big["products"].append(copy.deepcopy(big["products"][0]))
        with self.assertRaises(flow.NodeError) as cm:
            flow.bind(FakeSess(big), store.load_task(IID))
        self.assertEqual(cm.exception.ncode, "E_RESULT_INVALID")
        self.assertFalse(store.load_task(IID)["tag_used"])


DIRTY = "<script>alert(1)</script>\x1b[31mRED\x1b[0m ‮evil​\x07 <b>bold</b>\r\nnext line"


class Kept(unittest.TestCase):
    """Н-41: W_LEFT (what goInstaller kept after its rollback by design) read from any shape safely, cleaned, without
    repeats, at most 32; the other warnings and an unfinished rollback (``detail.left`` of the result) are not it."""

    def test_shapes(self):
        w = lambda left, code="W_LEFT": {"code": code, "message": "m", "detail": {"left": left}}  # noqa: E731
        r = {"status": "ok", "detail": {"left": ["product:goamnezia"]},
             "warnings": [w(["pkg:docker.io", "pkg:docker.io", 5, None, "", "pkg:\u202erunc\x1b<i>"]),
                          w(["pkg:x"], code="W_OTHER"), "junk", {"code": "W_LEFT", "detail": "x"}],
             "products": [{"warnings": [w(["img:alpine"])]}, "junk", {"warnings": "x"}]}
        self.assertEqual(result.kept(r), ["pkg:docker.io", "pkg: runc", "img:alpine"])
        for junk in (None, [], "x", {"warnings": "x"}, {"warnings": [w("x")]}, {"products": "x"}):
            self.assertEqual(result.kept(junk), [])
        many = {"warnings": [w(["pkg:%d" % i for i in range(64)])]}
        self.assertEqual(result.kept(many), ["pkg:%d" % i for i in range(32)])
        self.assertTrue(all(len(x) <= 80 for x in result.kept({"warnings": [w(["p" * 500])]})))


class Cleaning(RootCase):

    def test_message_reaches_the_screen_cleaned(self):
        for lang in ("ru", "en"):
            with mock.patch.dict(os.environ, {"KASKAD_LANG": lang}):
                i18n.set_lang(lang) if hasattr(i18n, "set_lang") else None
                for code, detail in (("E_INSTALL_FAILED", {"product": "goamnezia", "step": DIRTY}),
                                     ("E_PORT_BUSY", {"product": "govless", "proto": "tcp", "port": 443,
                                                      "holder": DIRTY}),
                                     ("E_SOMETHING_NEW", {}), ("E_" + "A" * 30 + "\x1b", {})):
                    t = flow.text(code, detail, DIRTY)
                    for bad in ("<", ">", "\x1b", "‮", "​", "\x07", "\r", "\n", "script"):
                        self.assertNotIn(bad, t, (code, bad))
                    self.assertIn("RED", t)

    def test_state_text_of_a_node_is_cleaned(self):
        n = {"id": "n-1", "host": nw.HOST, "port": 22, "state": "failed", "code": "E_INSTALL_FAILED",
             "detail": {"product": "goamnezia", "step": "product:goamnezia"}, "message": DIRTY,
             "products": [{"id": "goamnezia", "version": DIRTY, "mode": "lite", "domain": None}], "exits": []}
        pub = flow.public(n)
        blob = json.dumps(pub, ensure_ascii=False)
        for bad in ("<", "\x1b", "‮", "script"):
            self.assertNotIn(bad, blob)
        self.assertIn("product:goamnezia", pub["text"])               # К0 п. 11: the step is said


if __name__ == "__main__":
    unittest.main()


class Transfer(TaskCase):
    """К13.1: a file name of the node's answer never becomes a word of a command — only the names of our manifest."""

    def test_foreign_names_of_pkg_begin(self):
        shutil = __import__("shutil")
        shutil.copytree(os.path.join(self.base, "gwpkg-" + IID), store.pkg_dir(IID))
        for files in ([{"file": "evil.tar.gz", "size": 1, "have": 0}],
                      [{"file": "goinstaller.tar.gz;reboot", "size": 1, "have": 0}],
                      [{"file": "goinstaller.tar.gz", "size": 10 ** 9, "have": 0}],
                      [{"file": "goinstaller.tar.gz", "size": None, "have": -1}],
                      [{"file": "goinstaller.tar.gz", "size": None, "have": True}]):
            with open(store.pkg_dir(IID) + "/manifest.json") as f:
                m = json.load(f)
            size = next(c["size"] for c in m["components"] if c["file"] == "goinstaller.tar.gz")
            for x in files:
                if x["size"] is None:
                    x["size"] = size
            sess = FakeSess(None, raw=(json.dumps({"ok": True, "code": "OK", "files": files}) + "\n").encode())
            with self.assertRaises(flow.NodeError) as cm:
                flow.transfer(sess, store.load_task(IID))
            self.assertEqual(cm.exception.ncode, "E_RESULT_INVALID", files)
            self.assertEqual(sess.calls, ["pkg-begin"])               # nothing sent

    def test_info_validates_pending_rollback_and_partial_products(self):
        base = {"ok": True, "time": 1, "node": {"os": "ubuntu-24.04", "arch": "amd64", "mem_mb": 2048,
                                                "disk_free_mb": 10000}}
        ok = result.info(dict(base, pending_rollback=IID, partial_products=["goamnezia", "goamnezia", "evil"]))
        self.assertEqual(ok["pending_rollback"], IID)
        self.assertEqual(ok["partial_products"], ["goamnezia"])
        bad = result.info(dict(base, pending_rollback="bad;rm", partial_products="goamnezia"))
        self.assertIsNone(bad["pending_rollback"])
        self.assertEqual(bad["partial_products"], [])
