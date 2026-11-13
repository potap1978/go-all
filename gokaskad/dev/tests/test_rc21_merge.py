"""MERGE-21: the seams of the two branches of 3.3.7.21 — NODE-HDR and round 15 (exit names, holds, the header chip)
with GROUP-LAYOUTS (the layout templates of the groups).

* the names: «Расстановка выходов» (cards, preview, «вне уровней») prints the exits by the page's ``exitName`` — the
  pool's name of the row («AmneziaWG 2.0 · адрес», the name round 15 gives a node's exit from the start); an exit of a
  node whose pool row is not there yet (the policy came before the list of exits) is named by the ``where`` of its
  node's record, not by its id;
* the class and the family of a node's exit come from the inner name of its record («k-<iid8>-awg2-v4») or the pool
  row — never from the shown name (``where``), which round 15 added to the record;
* a node's exits placed again by their template (``HOOKS.replace`` → ``policy_ops.layout_replace``) are a write of
  state.json: the open «Группы» re-reads the policy by the ``state`` part of the stream (or the fingerprint poll of
  «Выходы»), the header chip polls ``nodes`` only."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


@unittest.skipUnless(shutil.which("node"), "нет node")
class ExitNameTest(unittest.TestCase):
    def run_js(self, script):
        src = read("pages/exits-groups.js")
        parts = [jsparts.const(src, c) for c in ("rows", "rowOf", "nodeWhere", "exitName")]
        js = "const K = { R: {} };\n" + "\n".join(parts) + "\n" + script
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(js)
            path = f.name
        try:
            res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.unlink(path)
        self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace")[-1500:])
        return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])

    def test_pool_name_then_the_node_record_then_the_id(self):
        out = self.run_js("""
const names = () => ["x1", "x2", "x3"].map(exitName);
const a = names();                                                     // nothing loaded: the ids, as before
K.R.exits = { loaded: true, data: { rows: [{ id: "x1", name: "AmneziaWG 2.0 · 192.0.2.10:51820" }] } };
K.R.nodes = { loaded: true, missing: false, data: { nodes: [{ id: "n1", exits: [
  { id: "x1", name: "k-0a1b2c3d-awg2-v4", where: "AmneziaWG 2.0 · 192.0.2.99:1" },
  { id: "x2", name: "k-0a1b2c3d-vless-v6", where: "VLESS · [2001:db8::1]:443" },
  { id: "x3", name: "k-0a1b2c3d-awg3-v4", where: "" }] }] } };
const b = names();
K.R.nodes.missing = true;                                              // a panel without exit nodes
const c = names();
console.log(JSON.stringify({ a, b, c }));
""")
        self.assertEqual(out["a"], ["x1", "x2", "x3"])
        # the pool row wins (its name may be the person's own); no row — the node's «where»; no «where» — the id,
        # never the inner name «k-…-v4»
        self.assertEqual(out["b"], ["AmneziaWG 2.0 · 192.0.2.10:51820", "VLESS · [2001:db8::1]:443", "x3"])
        self.assertEqual(out["c"], ["AmneziaWG 2.0 · 192.0.2.10:51820", "x2", "x3"])

    def test_the_layout_block_names_by_exit_name(self):
        """The chips of the preview and the lists of its lines («вне уровней», S1) — the same ``exitName`` (round 16, Н-129:
        through ``exitTag`` — a node's exit adds its node; any other exit is ``exitName`` as before)."""
        src = read("pages/exits-groups.js")
        for c in ("layChip", "layNames"):
            self.assertIn("exitTag", jsparts.const(src, c), c)
        self.assertIn(": exitName(id)", jsparts.const(src, "exitTag"))
        self.assertNotIn(".where", jsparts.function(src, "layPreviewBody"))


class NodeClassTest(unittest.TestCase):
    """``layouts.node_info``: the class and the family by the inner name of the record; ``where`` (round 15) is a
    word for the person — a record of another shape of it changes nothing."""

    def nodes(self, where):
        return {"nodes": [{"id": "n1", "host": "192.0.2.10", "name": "Хельсинки", "exits": [
            {"id": "x1", "name": "k-0a1b2c3d-awg2-v4", "family": 4, "kind": "awg", "where": where[0]},
            {"id": "x2", "name": "k-0a1b2c3d-vless-v6", "family": 6, "kind": "vless", "where": where[1]},
            {"id": "x3", "name": "k-0a1b2c3d-awg3-v6", "family": 6, "kind": "awg"}]}]}

    def test_where_never_drives_the_class(self):
        from kaskad.gw import layouts as L
        from kaskad.gw.nodes import store
        got = []
        for where in (("AmneziaWG 2.0 · 192.0.2.10:51820", "VLESS · [2001:db8::1]:443"),
                      ("VLESS · 192.0.2.10:443", "AmneziaWG 3.1 · 192.0.2.10:1"),      # a misleading word: no effect
                      (None, None)):
            with mock.patch.object(store, "exists", lambda: True), \
                    mock.patch.object(store, "load", lambda w=where: self.nodes(w)):
                own, order, labels = L.node_info()
            got.append(dict((k, (v["cls"], v["fam"], v["node"])) for k, v in own.items()))
            self.assertEqual(order, ["n1"])
        self.assertEqual(got[0], {"x1": ("awg20", "v4", "n1"), "x2": ("vless", "v6", "n1"), "x3": ("awg31", "v6", "n1")})
        self.assertEqual(got[1], got[0])
        self.assertEqual(got[2], got[0])


class RefreshChainTest(unittest.TestCase):
    """After a node's installation its exits stand by the template without a reload: ``layout_replace`` writes in a
    ``state.transaction``; the stream watches state.json («state») and nodes.json («nodes»); the panel re-reads the
    policy by «state» and «exits», the nodes by «nodes»; «Выходы» also re-reads the policy by its fingerprint poll."""

    def test_the_chain(self):
        import inspect
        from kaskad.gw import policy_ops
        from kaskad.gw.nodes import flow
        from kaskad.panel import sse
        self.assertIn("state.transaction()", inspect.getsource(policy_ops.layout_replace))
        self.assertIn("HOOKS.replace(ids[:1])", inspect.getsource(flow.add_exits))
        src = inspect.getsource(sse._watched)
        for part in ('("state", paths.state())', '("nodes", nodes_store.nodes_file())'):
            self.assertIn(part, src)
        app = read("app.js")
        res = re.search(r"const PART_RES = (\{.*?\});", app).group(1)
        parts = json.loads(re.sub(r"(\w+):", r'"\1":', res))
        self.assertIn("policy", parts["state"])
        self.assertIn("policy", parts["exits"])
        self.assertEqual(parts["nodes"], ["nodes"])
        self.assertIn('if (ch.indexOf("policy") >= 0) loadQuiet("policy");', app)   # «Выходы»: отпечаток раз в 10 с


if __name__ == "__main__":
    unittest.main()
