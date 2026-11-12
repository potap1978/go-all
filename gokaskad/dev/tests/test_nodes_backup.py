"""The exit nodes in the copy of the settings (SPEC-exit-node-install-key §7.4 п. 7): a copy taken with nodes brings
them back (the records, the gateway's key of each node, the pinned host key; never a task or a package); a copy
without nodes is as before (no file of nodes in it — an older Kaskad reads it) and leaves the nodes here alone."""

import json
import os
import shutil

from kaskad import backup
from kaskad.gw.nodes import flow, store
from tests.test_backup import PW, BackupCase
from tests import nodes_world as nw

IID = "7f3a9c21d4e85b60"


class NodesInTheCopy(BackupCase):

    def put_node(self):
        nid = flow.new_nid()
        store.add_node({"id": nid, "host": nw.HOST, "port": 22, "fp": "SHA256:x", "key_type": "ssh-ed25519",
                        "state": "ready", "iid": IID, "enrolled": True, "bound": True, "products": [],
                        "exits": [{"name": "k-7f3a9c21-awg2-v4", "id": "e-0000000001"}]})
        d = store.node_dir(nid)
        os.makedirs(d, 0o700, exist_ok=True)
        for name, text in (("key", "-----BEGIN OPENSSH PRIVATE KEY-----\nNODEKEY\n-----END OPENSSH PRIVATE KEY-----\n"),
                           ("key.pub", nw.PUBKEY + " kaskad-node:" + nid + "\n"),
                           ("known_hosts", "%s ssh-ed25519 AAAAhost\n" % nw.HOST)):
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
            os.chmod(os.path.join(d, name), 0o600)
        with store.locked():
            store.save_task({"schema": 1, "iid": IID, "nid": nid, "key": "KIK1.x.y", "step": "done"})
        os.makedirs(store.pkg_dir(IID), 0o700)
        return nid

    def test_nodes_come_back(self):
        self.old_node()
        nid = self.put_node()
        files = backup.payload(self.w.runner, backup.PARTS)["files"]
        self.assertEqual(sorted(r for r in files if "/nodes/" in r),
                         sorted([backup.F_NODES, backup.F_NODES_DIR + nid + "/key",
                                 backup.F_NODES_DIR + nid + "/key.pub", backup.F_NODES_DIR + nid + "/known_hosts"]))
        text = backup.export(self.w.runner, PW)["text"]
        self.assertNotIn("NODEKEY", text)                            # the copy is sealed
        self.new_node()
        shutil.rmtree(store.base())
        shutil.rmtree(os.path.dirname(store.pkg_dir(IID)))
        doc = backup.unseal(self.w.runner, text, PW)
        rows = dict((r["part"], r) for r in backup.preview(self.w.runner, doc)["parts"])
        self.assertIn("1", rows["exits"]["text"])
        res = backup.apply(self.w.runner, doc)
        n = store.must(store.load(), nid)
        self.assertEqual((n["host"], n["state"], n["exits"][0]["id"]), (nw.HOST, "ready", "e-0000000001"))
        with open(store.key_file(nid)) as f:
            self.assertIn("NODEKEY", f.read())
        self.assertEqual(nw.mode_of(store.key_file(nid)), 0o600)
        self.assertEqual(nw.mode_of(store.node_dir(nid)), 0o700)
        self.assertEqual(nw.mode_of(store.nodes_file()), 0o600)
        self.assertEqual(store.tasks(), [])                           # no task, no package
        self.assertFalse(os.path.exists(store.pkg_dir(IID)))
        self.assertNotIn("NODEKEY", self.log() + json.dumps(res, ensure_ascii=False))

    def test_copy_without_nodes(self):
        self.old_node()
        files = backup.payload(self.w.runner, backup.PARTS)["files"]
        self.assertEqual([r for r in files if "/nodes/" in r], [])
        self.assertFalse(os.path.exists(store.base()))               # taking a copy made no file of nodes
        text = backup.export(self.w.runner, PW)["text"]
        nid = self.put_node()                                         # nodes added here after the copy was taken
        backup.apply(self.w.runner, backup.unseal(self.w.runner, text, PW))
        self.assertEqual([n["id"] for n in store.load()["nodes"]], [nid])
        self.assertTrue(os.path.exists(store.key_file(nid)))

    def test_foreign_files_of_nodes_refused(self):
        self.old_node()
        self.put_node()
        doc = backup.payload(self.w.runner, backup.PARTS)
        for rel in ("files/etc/kaskad/nodes/tasks/%s.json" % IID, "files/etc/kaskad/nodes/n-0123abcd/../x",
                    "files/etc/kaskad/nodes/n-0123abcd/other"):
            bad = json.loads(json.dumps(doc))
            bad["files"][rel] = "x"
            bad["manifest"]["files"][rel] = {"sha256": backup._sha("x"), "size": 1}
            with self.assertRaises(backup.KaskadError, msg=rel):
                backup.check_payload(bad)


class SourceOfExits(BackupCase):
    """7.2 п. 5: an exit a node put into the pool has the node as its source in ``gw exits``; the others as before."""

    def test_source_node(self):
        from kaskad.gw import exits, ops
        from tests.fakes_gw import VLESS_A, VLESS_B, write_pool
        install = __import__("tests.fakes_gw", fromlist=["install_parser"]).install_parser
        install()
        write_pool([VLESS_A, VLESS_B])
        rows = dict((r["id"], r) for r in ops.exits_view(self.w.runner))
        self.assertEqual([r["source"] for r in rows.values()], [None, None])
        self.assertFalse(store.exists())                              # reading made no file of nodes
        nid = flow.new_nid()
        store.add_node({"id": nid, "host": nw.HOST, "port": 22, "state": "ready",
                        "exits": [{"name": "k-x-awg2-v4", "id": exits.exit_id(VLESS_A)}]})
        rows = dict((r["id"], r) for r in ops.exits_view(self.w.runner))
        self.assertEqual(rows[exits.exit_id(VLESS_A)]["source"], {"kind": "node", "id": nid})
        self.assertIsNone(rows[exits.exit_id(VLESS_B)]["source"])
        # the readers of the field: the text of «gw exits» and the summary of the wizard take a node as no subscription
        out, _err = self.ok("gw", "exits")
        self.assertIn(rows[exits.exit_id(VLESS_A)]["name"], out)
        from kaskad.setup import steps
        self.assertEqual(steps._summary_subs([rows[exits.exit_id(VLESS_A)]]), [])
