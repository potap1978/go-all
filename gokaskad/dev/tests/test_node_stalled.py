"""REV-NODE-HDR (pre-existing item): an installation whose service was killed hard (SIGKILL, OOM;
kaskad-exit-node@.service has Restart=no) left the node «ставится» for ever — ``running`` came from the task alone; the
header mark of NODE-HDR showed «ставится · N из 5» on every page. Now flow.stalled: the task not written for STALL_S and
its unit enabled but neither active nor starting — the list shows the node «прервано» (an install) or «не убрано»
(the rollback) with «Проверить снова» and «Удалить»; delete is no longer refused as «busy». A live long install (its unit
active) is never misjudged; a fresh task never asks systemd; an install of ``add --foreground`` (no unit) is never
stalled."""

import unittest
from unittest import mock

from kaskad.gw.nodes import flow, store
from kaskad.panel import nodes as pnodes
from tests.test_nodes_flow import FlowCase
from tests import nodes_world as nw

class Res(object):
    def __init__(self, out):
        self.out, self.ok = out, True


class Runner(object):
    """systemctl show: the props of the unit, every call kept."""

    def __init__(self, active="failed", file_state="enabled", boom=False):
        self.calls, self.active, self.file_state, self.boom = [], active, file_state, boom

    def run(self, argv, timeout=None):
        self.calls.append(list(argv))
        if self.boom:
            raise OSError("no systemctl")
        return Res("ActiveState=%s\nUnitFileState=%s\n" % (self.active, self.file_state))


def _iid():
    for cand in ("0" * 16, "0" * 12, "i-" + "0" * 16, "0" * 32, "a1b2c3d4e5f6a7b8"):
        if store.IID.match(cand):
            return cand
    raise AssertionError("no iid shape for store.IID: " + store.IID.pattern)


class StalledTest(unittest.TestCase):

    def setUp(self):
        self.now = 1_000_000.0
        p = mock.patch.object(flow, "_now", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)
        self.iid = _iid()

    def task(self, age, **kw):
        return dict({"iid": self.iid, "nid": "n-0000000a", "step": "wait", "updated": int(self.now - age)}, **kw)

    def test_a_hard_killed_install_is_stalled(self):
        r = Runner(active="failed")
        self.assertTrue(flow.stalled(self.task(flow.STALL_S + 60), r))
        self.assertEqual(r.calls, [["systemctl", "show", "-p", "ActiveState", "-p", "UnitFileState", flow.UNIT % self.iid]])
        self.assertTrue(flow.stalled(self.task(flow.STALL_S + 60), Runner(active="inactive")))

    def test_a_live_long_install_is_not_misjudged(self):
        """A quiet product step of 40 minutes: the task not written, the unit active (or starting again) — running."""
        for state in ("active", "activating", "deactivating", "reloading"):
            self.assertFalse(flow.stalled(self.task(40 * 60), Runner(active=state)), state)

    def test_a_fresh_task_never_asks_systemd(self):
        r = Runner(active="failed")
        self.assertFalse(flow.stalled(self.task(flow.STALL_S - 5), r))
        self.assertEqual(r.calls, [])

    def test_not_stalled_without_a_unit_runner_or_answer(self):
        old = flow.STALL_S + 60
        self.assertFalse(flow.stalled(self.task(old), Runner(active="inactive", file_state="disabled")))   # --foreground
        self.assertFalse(flow.stalled(self.task(old), None))
        self.assertFalse(flow.stalled(self.task(old), Runner(boom=True)))
        self.assertFalse(flow.stalled(self.task(old, halt="E_X"), Runner()))         # halted: its own words already
        self.assertFalse(flow.stalled(self.task(old, step="done"), Runner()))
        self.assertFalse(flow.stalled(self.task(old, iid="../x"), Runner()))
        self.assertFalse(flow.stalled(None, Runner()))


class RowTest(unittest.TestCase):
    """The panel's row of a node whose install task went quiet: dead — «прервано», not running, halted (the header
    mark: «нужна помощь»); alive — «ставится» as before."""

    def setUp(self):
        self.now = 1_000_000.0
        for p in (mock.patch.object(flow, "_now", lambda: self.now),
                  mock.patch.object(flow, "public", lambda n, snap=None: {"id": n["id"], "state": n.get("state"),
                                                                        "code": n.get("code"), "text": "words"}),
                  mock.patch.object(flow, "deleting", lambda n: False)):
            p.start()
            self.addCleanup(p.stop)
        self.iid = _iid()
        self.node = {"id": "n-0000000a", "host": "192.0.2.10", "state": "installing", "iid": self.iid, "exits": []}
        self.t = {"iid": self.iid, "nid": "n-0000000a", "step": "wait", "updated": int(self.now - flow.STALL_S - 60),
                  "created": int(self.now - 3600), "progress": {"step": "x", "index": 6, "total": 12}}

    def row(self, runner, node=None):
        with mock.patch.object(pnodes, "_task", lambda n: self.t):
            return pnodes._row(node or self.node, {}, runner)

    def test_dead_install_shows_interrupted_with_retry_and_delete(self):
        p = self.row(Runner(active="failed"))
        self.assertEqual((p["running"], p["halted"], p["state"], p["code"]), (False, True, "check_again", "E_SERVICE_DEAD"))
        self.assertIn("прервано", p["text"])
        self.assertTrue(p["ring"]["error"])
        self.assertEqual(p["ring"]["stage"], 3)                                      # where it stopped

    def test_dead_rollback_shows_not_cleaned(self):
        p = self.row(Runner(active="failed"), dict(self.node, state="purging"))
        self.assertEqual((p["running"], p["halted"], p["state"], p["code"]), (False, True, "stuck", "E_SERVICE_DEAD"))
        self.assertIsNone(p["ring"])

    def test_live_install_and_no_runner_stay_running(self):
        for runner in (Runner(active="active"), None):
            p = self.row(runner)
            self.assertEqual((p["running"], p["halted"], p["state"]), (True, False, "installing"))

    def test_the_list_asks_only_while_a_node_works(self):
        """GET /api/gw/nodes gives a runner to the rows only when a node is at a working step; the route is marked
        ``runs`` (a GET that may run systemctl — a foreign page is refused, routes.py)."""
        from kaskad.panel import routes
        r = next(x for x in routes.ROUTES if x.method == "GET" and x.pattern == r"/api/gw/nodes")
        self.assertTrue(r.runs)


class DeleteGateTest(FlowCase):
    """flow.delete: a node at a working step is «busy» — unless its service is dead (stalled): then it goes."""

    def test_delete_of_a_dead_install(self):
        res = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com"), nw.ui(), follow=False)
        t = flow.run(res["iid"], stop="access")
        store.update_node(res["node"], state="installing")
        store.update_task(res["iid"], step="wait")
        runner = mock.Mock()
        runner.run.return_value = Res("ActiveState=active\nUnitFileState=enabled\n")
        self.clock[0] += flow.STALL_S + 60
        with self.assertRaises(flow.ConflictError):                   # alive: still busy
            flow.delete(res["node"], runner=runner)
        runner.run.return_value = Res("ActiveState=failed\nUnitFileState=enabled\n")
        with mock.patch("kaskad.gw.ops.exit_del"):
            out = flow.delete(res["node"], runner=runner)
        self.assertEqual(out["node"], res["node"])
        self.assertIsNone(store.get(store.load(), res["node"]))
        self.assertIsNotNone(t)


if __name__ == "__main__":
    unittest.main()
