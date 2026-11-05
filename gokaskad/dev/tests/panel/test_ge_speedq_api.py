"""The routes of «Измерить скорость всех» and of the fingerprint of «Группы» / «Все выходы» (бриф
BRIEF-code-groups-exits-api-2026-11-03 п. 2 и 6): the login and the admin header as the routes next to them, no
unknown field, the dry run, 202 / 409 / 404 with their data, the words of every reason, the stop; ``/api/gw/exits/fp``
— its parts, ETag and 304. The queue itself — tests/gw/test_ge_speedq.py; here ``queue.start/plan/stop`` are
stand-ins (no systemd-run), ``queue.view`` is real (the file)."""

import json
import os
from unittest import mock

from kaskad.gw import policy_ops as pops
from kaskad.gw.probe import queue
from tests.panel.panelcase import PanelCase

QID = "0123456789"


def doc(**kw):
    d = {"v": 1, "id": QID, "state": "running", "group": "main", "tier": None, "force": False, "by": "panel",
         "created": 1, "started": 1, "ended": None, "hb": 10 ** 10, "stop": None, "why": None, "seq": 3,
         "need_b": 0,
         "items": [{"id": "e-aaaaaaaaaa", "state": "done", "why": None, "down": 50.0, "up": None,
                    "up_why": "budget_day"},
                   {"id": "e-bbbbbbbbbb", "state": "skipped", "why": "speed_skip"},
                   {"id": "e-cccccccccc", "state": "failed", "why": "connect", "why_args": {"what": "ECONNREFUSED"}},
                   {"id": "e-dddddddddd", "state": "run", "phase": "up", "bytes": 1000, "mbps": 12.5},
                   {"id": "e-eeeeeeeeee", "state": "wait", "why": "gap", "until": 10 ** 10}]}
    d.update(kw)
    return d


class SpeedqApiTest(PanelCase):
    def setUp(self):
        super().setUp()
        self.asked = []

        def start(runner, gid, tier=None, force=False, by="panel", st=None, now=None):
            self.asked.append(("start", gid, tier, force, by))
            if gid == "g-222222":
                raise queue._refuse("busy", {"queue": {"id": QID}})
            if gid == "g-999999":
                raise queue._gone("group", gid)
            return dict(doc(state="queued"), counts={"total": 3})

        def plan(st, gid, tier=None, force=False, now=None, pool=None):
            self.asked.append(("plan", gid, tier, force))
            return {"group": gid, "tier": tier, "items": [], "n": 0, "need_b": 0, "left_b": 0, "day_b": 0, "over": []}

        def stop(runner, now=None):
            self.asked.append(("stop",))
            return None
        for p in (mock.patch.object(queue, "start", start), mock.patch.object(queue, "plan", plan),
                  mock.patch.object(queue, "stop", stop)):
            p.start()
            self.addCleanup(p.stop)

    def put(self, d):
        os.makedirs(os.path.dirname(queue.path()), exist_ok=True)
        with open(queue.path(), "w") as f:
            json.dump(d, f)

    def test_login_and_the_admin_header(self):
        for method, path in (("GET", "/api/gw/speedtest"), ("GET", "/api/gw/exits/fp"),
                             ("POST", "/api/gw/groups/main/speedtest"), ("POST", "/api/gw/speedtest/stop")):
            r = self.call(method, path, {} if method == "POST" else None, tunnel=False)
            self.assertEqual(r.status, 401, (method, path, r))
        for path in ("/api/gw/groups/main/speedtest", "/api/gw/speedtest/stop"):
            self.assertEqual(self.call("POST", path, {}, csrf=False).status, 403, path)
        self.assertEqual(self.asked, [])

    def test_get_none_then_the_queue_with_the_words(self):
        self.assertIsNone(self.ok("GET", "/api/gw/speedtest")["queue"])
        self.put(doc())
        q = self.ok("GET", "/api/gw/speedtest")["queue"]
        self.assertEqual((q["id"], q["state"]), (QID, "running"))
        self.assertEqual(q["counts"], {"total": 4, "done": 1, "failed": 1, "stopped": 0, "left": 2, "skipped": 1})
        it = dict((x["id"], x) for x in q["items"])
        self.assertTrue(it["e-aaaaaaaaaa"]["up_why_text"])
        self.assertTrue(it["e-bbbbbbbbbb"]["why_text"])
        self.assertIn("ECONNREFUSED", it["e-cccccccccc"]["why_text"])
        self.assertEqual((it["e-dddddddddd"]["phase"], it["e-dddddddddd"]["mbps"]), ("up", 12.5))
        self.assertNotIn("gw_probe", it["e-eeeeeeeeee"]["why_text"])   # the pause has its words, not the key
        self.assertTrue(it["e-eeeeeeeeee"]["why_text"])
        self.put(doc(hb=1))                                    # the worker is silent: shown as lost
        self.assertEqual(self.ok("GET", "/api/gw/speedtest")["queue"]["state"], "lost")
        self.err(400, "GET", "/api/gw/speedtest?x=1")

    def test_start_dry_refusals_stop(self):
        r = self.call("POST", "/api/gw/groups/main/speedtest", {"tier": "t2", "force": True})
        self.assertEqual(r.status, 202, r)
        self.assertEqual(r.json()["queue"]["state"], "queued")
        self.assertEqual(self.asked[-1], ("start", "main", "t2", True, "panel"))
        p = self.ok("POST", "/api/gw/groups/main/speedtest", {"dry": True})
        self.assertEqual((p["n"], p["over"]), (0, []))
        self.assertEqual(self.asked[-1], ("plan", "main", None, False))
        e = self.err(409, "POST", "/api/gw/groups/g-222222/speedtest", {})
        self.assertEqual((e["code"], e["data"]["queue"]), ("busy", {"id": QID}))
        self.err(404, "POST", "/api/gw/groups/g-999999/speedtest", {})
        n = len(self.asked)
        self.err(400, "POST", "/api/gw/groups/main/speedtest", {"all": True})
        self.err(400, "POST", "/api/gw/speedtest/stop", {"x": 1})
        self.assertEqual(len(self.asked), n)                   # refused before the queue was asked
        self.assertIsNone(self.ok("POST", "/api/gw/speedtest/stop", {})["queue"])
        self.assertEqual(self.asked[-1], ("stop",))

    def test_the_fingerprint(self):
        r = self.call("GET", "/api/gw/exits/fp")
        self.assertEqual(r.status, 200, r)
        a = r.json()
        self.assertEqual(sorted(a["parts"]), ["exits", "policy", "ranks", "speedq"])
        etag = r.headers["etag"]
        self.assertEqual(etag, '"fp-%s"' % a["fp"])
        self.assertEqual(self.call("GET", "/api/gw/exits/fp", headers={"If-None-Match": etag}).status, 304)
        self.put(doc())
        b = self.ok("GET", "/api/gw/exits/fp")
        self.assertNotEqual(a["fp"], b["fp"])
        self.assertNotEqual(a["parts"]["speedq"], b["parts"]["speedq"])
        self.assertEqual([a["parts"][k] for k in ("exits", "policy", "ranks")],
                         [b["parts"][k] for k in ("exits", "policy", "ranks")])
        self.err(400, "GET", "/api/gw/exits/fp?x=1")
