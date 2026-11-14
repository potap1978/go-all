"""T-release-33721 F-ev: «Start» on «Вход» sets the password — the server ends the session of the page and the answer
brings another cookie. The event stream of the old session must not come back with the old cookie (one
«401 api/setup/events» in the console): setup.js submitPw closes it before the request and opens it after the
answer. The real startEvents/submitPw of setup.js (tests/jsparts.py) in node with a fake EventSource that remembers
the cookie it was opened with. Skipped without node."""

import json
import os
import shutil
import subprocess
import unittest

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SETUP_JS = os.path.join(ROOT, "lib", "kaskad", "panel", "static", "setup", "setup.js")

NODE = r"""
const LOG = [];
let cookie = "old";
class ES {
  constructor(url) { this.url = url; this.cookie = cookie; this.closed = false; this.readyState = 1; ES.made.push(this); LOG.push("open:" + cookie); }
  addEventListener() {}
  close() { this.closed = true; this.readyState = 2; LOG.push("close:" + this.cookie); }
}
ES.made = [];
globalThis.window = { EventSource: ES };
const MOCK = false;
const S = { busy: {}, sys: null };
const now = () => 0, onJob = () => {}, stateSoon = () => {}, pollJob = () => {}, render = () => {}, t = (k) => k;
let U = {};
const ui = () => U;
let answer = null, lose = false;
async function step(name, body) {
  LOG.push("step:" + name + ":" + (es ? "stream-open" : "stream-closed"));
  // the retry timer of an earlier error fires while the request is on its way (setup.js onerror)
  if (!es && !S.sys) startEvents();
  await new Promise((r) => setTimeout(r, 5));
  if (lose) S.sys = { kind: "login" };
  if (answer.ok) cookie = "new";
  return answer;
}
let failState = false;
async function loadState() {
  LOG.push("state");
  if (failState) throw Object.assign(new Error("no connection"), { net: true });       // api() of setup.js: no answer
}
%s
const out = {};
async function run(name, a, o) {
  LOG.length = 0; ES.made.length = 0; cookie = "old"; es = null; S.sys = null; lose = !!(o && o.lose);
  failState = !!(o && o.failState);
  answer = a; U = { pw: "0123456789-abc" };
  startEvents();
  let threw = false;
  try { await submitPw(); } catch (e) { threw = true; }
  out[name] = { log: LOG.slice(), made: ES.made.map((x) => x.cookie + (x.closed ? ":closed" : ":open")), err: U.err || "",
                threw };
}
(async () => {
  await run("ok", { ok: true });
  await run("refused", { ok: false, error: { text: "short" } });
  await run("lost", { ok: false }, { lose: true });
  await run("state-lost", { ok: true }, { failState: true });
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "нет node")
class PasswordStreamTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SETUP_JS, encoding="utf-8") as f:
            js = f.read()
        parts = [jsparts.const(js, "es", keyword="let")] + [jsparts.function(js, n) for n in ("startEvents", "submitPw")]
        p = subprocess.run(["node", "-e", NODE % "\n".join(parts)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        if p.returncode != 0:
            raise AssertionError(p.stderr)
        cls.got = json.loads(p.stdout)

    def test_the_stream_is_closed_during_the_request_and_opened_with_the_new_cookie(self):
        g = self.got["ok"]
        self.assertEqual(g["log"], ["open:old", "close:old", "step:password:stream-closed", "state", "open:new"])
        self.assertEqual(g["made"], ["old:closed", "new:open"])               # nothing opened with the old cookie after

    def test_a_refused_password_keeps_the_session_and_the_stream_comes_back(self):
        g = self.got["refused"]
        self.assertEqual(g["log"], ["open:old", "close:old", "step:password:stream-closed", "open:old"])
        self.assertEqual((g["made"], g["err"]), (["old:closed", "old:open"], "short"))

    def test_a_lost_session_opens_nothing(self):
        g = self.got["lost"]
        self.assertEqual(g["log"], ["open:old", "close:old", "step:password:stream-closed"])
        self.assertEqual(g["made"], ["old:closed"])

    def test_no_answer_to_the_state_after_the_password_still_opens_the_stream(self):
        # review of 789797ff, item 1: loadState() threw (no connection) — the stream was left closed for good
        g = self.got["state-lost"]
        self.assertEqual(g["log"], ["open:old", "close:old", "step:password:stream-closed", "state", "open:new"])
        self.assertEqual((g["made"], g["threw"]), (["old:closed", "new:open"], False))


if __name__ == "__main__":
    unittest.main()
