"""No external requests. Response shapes mirror the iwtsy HTTP and SSE protocol."""
import io
import json
import unittest
from unittest.mock import patch

from kaskad.gw.nodes import iwtsy


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self.host = "1.1.1.1"
        self.start = dict(port=22, target="1.1.•••.•••", check_id="abc",
                          nodes=[dict(id=str(i)) for i in range(3)])
        self.done = dict(t="check_done", cid="abc", ok=3, total=3, pct=100, verdict="ok", timed_out=False)
        self.answers = [dict(t="node_result", cid="abc", node=n, tone="ok", final=True) for n in self.start["nodes"]]
        iwtsy._RECENT.clear()
        self.addCleanup(iwtsy._RECENT.clear)
        client = patch.object(iwtsy.http.client, "HTTPSConnection")
        self.client = client.start()
        self.addCleanup(client.stop)

    def run_check(self, port=22):
        def response(raw):
            f = io.BytesIO(raw)
            f.status = 200
            return f
        stream = b": ping\n\n" + b"".join(b"data: " + json.dumps(x).encode() + b"\n\n"
                                         for x in self.answers + [self.done])
        self.client.return_value.getresponse.side_effect = [response(json.dumps(self.start).encode()), response(stream)]
        return iwtsy.check(self.host, port, consent=True, node_id="a")

    def test_no_request_for_missing_consent_or_non_public_target(self):
        for host in ("127.0.0.1", "0.0.0.0", "10.1.1.1", "100.64.0.1", "::1", "224.0.0.5", "invalid", "169.254.1.1"):
            self.assertEqual(iwtsy.check(host, consent=True)["verdict"], "unavailable")
        for consent in (False, 1, "true", None):
            self.assertEqual(iwtsy.check(self.host, consent=consent)["verdict"], "unavailable")
        self.assertEqual(iwtsy.check(self.host)["verdict"], "unavailable")
        self.client.assert_not_called()

    def test_only_target_and_port_no_secret_or_location_in_result(self):
        self.start.update(port=2222)
        self.answers.insert(0, dict(self.answers[0], tone="bad", final=False, banner="private"))
        result = self.run_check(2222)
        self.assertEqual(result["verdict"], "ok")
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("nodes", result)
        for call in self.client.call_args_list:
            self.assertEqual(call.args, ("iwtsy.com",))
        post, get = self.client.return_value.request.call_args_list
        self.assertEqual(post.args[:2], ("POST", "/api/check"))
        self.assertEqual(json.loads(post.args[2]), {"port": 2222, "target": self.host})
        self.assertEqual(post.args[3]["Cookie"], "iwtsy_consent=yes")
        self.assertEqual(get.args[:2], ("GET", "/api/check/abc/events"))

    def test_only_distinct_responding_regions_count(self):
        for n, region in zip(self.start["nodes"], ("North", " north ", "East")):
            n["region"] = region
        self.assertEqual(self.run_check()["regions"], 2)
        self.start["nodes"][1].update(region="West")
        self.assertEqual(self.run_check()["regions"], 3)
        self.answers[0]["tone"] = "bad"
        self.done.update(ok=2, pct=67, verdict="lossy")
        self.assertEqual(self.run_check()["regions"], 2)

    def test_wrong_session_inconsistent_counts_timeout_or_missing_answers(self):
        for key, val in (("cid", "wrong"), ("total", 4), ("ok", True), ("ok", 2), ("timed_out", True),
                         ("verdict", "banned"), ("pct", 17)):
            with patch.dict(self.done, {key: val}):
                self.assertEqual(self.run_check()["verdict"], "unavailable")
        for key, val in (("target", "1.2.•••.•••"), ("port", 80), ("check_id", "../")):
            with patch.dict(self.start, {key: val}):
                self.assertEqual(self.run_check()["verdict"], "unavailable")
        self.answers.pop()
        self.assertEqual(self.run_check()["verdict"], "unavailable")
        self.assertFalse(iwtsy._RECENT)

    def test_closed_port_and_cached_daily_average_never_count_as_block(self):
        for answer in self.answers:
            answer.update(tone="warn")
        self.done.update(ok=0, pct=0, verdict="closed")
        self.assertEqual(self.run_check()["verdict"], "closed")
        self.start.update(cached=True, total=3, ok=0, pct=2, verdict="banned", nodes=[])
        result = self.run_check()
        self.assertTrue(result["cached"])
        self.assertEqual(result["pct"], 2)
        self.assertNotIn("repeated", result)

    def test_two_separate_fresh_failures_but_no_stale_or_other_node(self):
        for answer in self.answers:
            answer.update(tone="bad")
        self.done.update(ok=0, pct=0, verdict="banned")
        with patch.object(iwtsy.time, "monotonic") as clock:
            for when, repeated in [(1, False), (30, False), (62, True), (2000, False)]:
                clock.return_value = when
                self.assertEqual(bool(self.run_check().get("repeated")), repeated)
            other = dict(self.done, ts=1700000000, cached=False)
            iwtsy._compare("another-node", other)
            self.assertNotIn("previous", other)
            self.done.update(verdict="closed")
            self.assertFalse(self.run_check().get("repeated"))
            clock.return_value += 120
            self.done.update(verdict="banned")
            self.assertFalse(self.run_check().get("repeated"))

    def test_timeout_releases_busy_slot(self):
        self.client.side_effect = TimeoutError()
        self.assertEqual(iwtsy.check(self.host, consent=True)["verdict"], "unavailable")
        self.assertNotIn(self.host, iwtsy._BUSY)
        with patch.object(iwtsy, "_BUSY", {self.host}):
            self.assertEqual(iwtsy.check(self.host, consent=True)["verdict"], "busy")
