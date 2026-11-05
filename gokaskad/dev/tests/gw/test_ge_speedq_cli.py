"""``kaskadctl gw speedtest-all / speedtest-status / speedtest-stop`` (бриф BRIEF-code-groups-exits-api-2026-11-03 п. 2)
on the live world of T10: the dry run says what and why not, the start runs the worker unit with ``--queue <id>``, a
second start while it runs is refused (409 «busy»), the status and the stop. The test of each exit — test_ge_speedq."""

from unittest import mock

from kaskad import errors
from kaskad.gw.probe import queue
from tests.gw.test_s1_t10 import T10Case


class SpeedqCliTest(T10Case):
    def setUp(self):
        super().setUp()
        self.active = [False]
        self.w.runner._handlers[:0] = [                      # before the world's own «systemctl»
            (["systemctl", "is-active", queue.UNIT],
             lambda argv, inp: (0, "active\n", "") if self.active[0] else (3, "inactive\n", "")),
            (["systemctl", "stop", "--no-block", queue.UNIT], (0, "", ""))]
        self.gid = self.pol()["groups"][0]["id"]
        self.whys = {}
        p = mock.patch.object(queue, "_skip_why", lambda e, *a: self.whys.get(e["id"]))
        p.start()
        self.addCleanup(p.stop)

    def test_dry_start_busy_status_stop(self):
        self.whys = {self.vid: "speed_skip", self.aid: "off"}
        rc, doc, err = self.run_json("gw", "speedtest-all", self.gid, "--dry")
        self.assertEqual(rc, 0, err)
        self.assertEqual(sorted((i["id"], i["state"], i["why"]) for i in doc["items"]),
                         sorted([(self.vid, "skipped", "speed_skip"), (self.aid, "skipped", "off")]))
        out, _ = self.ok("gw", "speedtest-all", self.gid, "--dry")
        self.assertEqual(len(out.strip().splitlines()), 3)    # the plan and a line a skipped exit with its reason
        rc, doc, _ = self.run_json("gw", "speedtest-all", self.gid)
        self.assertEqual((rc, doc["data"]["why"]), (errors.CONFLICT, "nothing"))
        self.assertEqual(self.w.runner.commands(["systemd-run", "--unit=kaskad-gw-speedq"]), [])
        self.whys = {}
        rc, doc, err = self.run_json("gw", "speedtest-all", self.gid)
        self.assertEqual(rc, 0, err)
        qid = doc["queue"]["id"]
        argv = self.w.runner.commands(["systemd-run", "--unit=kaskad-gw-speedq"])[-1]
        self.assertEqual(argv[-2:], ["--queue", qid])
        self.active[0] = True
        rc, doc, _ = self.run_json("gw", "speedtest-all", self.gid)
        self.assertEqual((rc, doc["data"]["why"], doc["data"]["queue"]["id"]), (errors.CONFLICT, "busy", qid))
        out, _ = self.ok("gw", "speedtest-status")
        self.assertEqual(len(out.strip().splitlines()), 3)    # the head and a line an exit
        rc, doc, _ = self.run_json("gw", "speedtest-stop")
        self.assertEqual((rc, doc["queue"]["state"], bool(doc["queue"]["stop"])), (0, "queued", True))
        self.active[0] = False                                 # its worker ended: the stop ends it here
        rc, doc, _ = self.run_json("gw", "speedtest-stop")
        self.assertEqual(doc["queue"]["state"], "stopped")
        self.assertEqual([i["state"] for i in doc["queue"]["items"]], ["stopped", "stopped"])
        rc, doc, _ = self.run_json("gw", "speedtest-all", "g-999999")
        self.assertEqual((rc, doc["ok"]), (errors.CONFLICT, False))
