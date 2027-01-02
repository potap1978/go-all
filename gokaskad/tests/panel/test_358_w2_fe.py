"""Wave 2 deep frontend bug-hunt, NODE-STILL closure safety, race conditions,
and closure of all 5 non-blocking Wave 1 findings from board #37:

1. #37 Noticeable #1: applySshTarget(..., fromBulk) clears stale W.sshUser on plain-host paste/bulk replace
   while preserving it on blur of an already-stripped host.
2. #37 Noticeable #2: parseSshTarget aborts smart extraction on out-of-range explicit port tokens
   ([ipv6]:99999, ssh -p 99999, ssh -p0, ssh -p123456, ssh://host:0, ssh://host:99999, root@host:99999),
   and preserves ssh://host:80 instead of losing port 80 to http:// normalization.
3. #37 Nitpick #3: Step 2 whyNot() uses showNoDom = !W.more && canReality so expanded Customize view
   never tells users to click an unrendered Reality button.
4. #37 Nitpick #4: Step 1 restores focus to live pw / addr input after error banner (W.err / empty password),
   both on replaceChildren and on NODE-STILL repeated error, while still skipping focus on phone.
5. #37 Nitpick #5: parseSshTarget compares against untrimmed raw string (cleaning trailing spaces),
   and start(W) guards empty W.host after applySshTarget (e.g. typing '""').
6. NODE-STILL closure safety & DOM sync:
   - port input _kv sync prevents stale port display after pasting -p 22 over manual 2222
   - step3 restart button reads live W.node.port
   - step3 support copyBtn uses _still so updated support payload refreshes handler
   - dropBtn reads live cur.st.record and uses _still
   - step2 ok()/whyNot()/submit() read live W.st & W.choice
7. Async race & lifecycle safety in pages/nodes.js:
   - closing dialog while N.add is in flight cancels orphaned server session
   - double-clicking password Next while N.password is pending never triggers empty-password error
   - stale poll(W) response with lower updated never rolls back newer W.st
   - concurrent pollNode + retryDoneNode + showAccess + toggleDockerLock:
     * pollNode never wipes W.xui / W.access
     * stale pollNode never reverts toggleDockerLock
     * showAccess double-click guard & network-error recovery
     * toggleDockerLock network-error recovery
     * retryDoneNode uses separate _pollSeq so it does not abort concurrent showAccess/toggleDockerLock
8. Quick Start Wizard setup/setup.js nodeUxRow & nodeSig:
   - n.restart===true with halted===true opens openNodeWin({again})
   - partial-legs (E_LEGS_SOME) and 0/N offer double-click-guarded retry reloading nodes+exits
   - kaskad_v6===false suppresses retry only when down exits are all IPv6
   - ready node without pool exits does not stay stuck saying "installing..."
   - nodeSig tracks state and code changes
9. Panel app.js exit-node races & cleanup:
   - ndRetry double-click guard + ND_PURGE cleanup on stuck retry error
   - ndDel double-delete guard + ND_PURGE cleanup when !r.purging
   - ndSub excludes ND_XDEL_IDS, state=unknown/nodata, and enabled=false from partial-legs warning,
     shows purgingW chip for ND_XDEL_IDS, disables retry button while ND_RETRYING
   - ndHdrSync prunes deleted IDs from ND_OPEN & ND_COMPAT_HEALED and clears confirmed compatHealed
"""

import json
import os
import re
import shutil
import subprocess
import unittest

from tests import jsparts
from tests.panel.test_358_w1_ux import _dom_harness, _read, _run_node

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = shutil.which("node") is not None


@unittest.skipUnless(HAS_NODE, "node is required")
class Wave2FrontendBugsTest(unittest.TestCase):

    def test_w1_finding1_stale_ssh_user_cleared_on_bulk_plain_host_kept_on_blur(self):
        """#37 Noticeable #1: Bulk-pasting a plain IP/domain clears stale W.sshUser, while blur on stripped host keeps it."""
        for lang in ("ru", "en"):
            script = _dom_harness(lang) + r"""
const h = makeHost();
ctx.window.KaskadNodeAdd.open(h, {});
const d = h.getDlg();
const getAddr = () => d.body.querySelector('[data-nw-addr="1"]');
const getHint = () => (d.body.querySelector(".gx-hint") || {}).textContent || "";

// 1) Paste non-root user@host -> warning appears
let a = getAddr();
a.dispatch("paste");
a.value = "ubuntu@203.0.113.10";
a.dispatch("input");
const afterUser = { val: getAddr().value, hint: getHint() };

// 2) Blur already-stripped host -> warning MUST stay (fromBulk=false)
a = getAddr();
a.dispatch("blur");
const afterBlur = { val: getAddr().value, hint: getHint() };

// 3) Bulk-paste plain IP -> warning MUST clear (fromBulk=true)
a = getAddr();
a.dispatch("paste");
a.value = "198.51.100.5";
a.dispatch("input");
const afterPlainIp = { val: getAddr().value, hint: getHint() };

// 4) Paste another non-root user, then bulk-replace with plain domain without paste event
a = getAddr();
a.dispatch("paste");
a.value = "debian@203.0.113.20";
a.dispatch("input");
const afterUser2 = getHint();
a = getAddr();
a.value = "node.example.com";
a.dispatch("input");
const afterPlainDom = { val: getAddr().value, hint: getHint() };

ctx.window.KaskadNodeAdd.close();
console.log(JSON.stringify({ afterUser, afterBlur, afterPlainIp, afterUser2, afterPlainDom }));
"""
            res = _run_node(script)
            self.assertEqual(res["afterUser"]["val"], "203.0.113.10", lang)
            self.assertIn("ubuntu", res["afterUser"]["hint"], lang)
            self.assertIn("ubuntu", res["afterBlur"]["hint"], lang)
            self.assertEqual(res["afterPlainIp"]["val"], "198.51.100.5", lang)
            self.assertNotIn("ubuntu", res["afterPlainIp"]["hint"], lang)
            self.assertIn("debian", res["afterUser2"], lang)
            self.assertEqual(res["afterPlainDom"]["val"], "node.example.com", lang)
            self.assertNotIn("debian", res["afterPlainDom"]["hint"], lang)

    def test_w1_finding2_and_5_parse_ssh_target_out_of_range_ports_and_trailing_spaces(self):
        """#37 Noticeable #2 & Nitpick #5: Invalid explicit ports abort extraction; ssh://:80 kept; trailing spaces parsed."""
        fn = jsparts.function(_read("pages/nodes.js"), "parseSshTarget")
        cases = [
            # Invalid explicit ports must abort smart extraction (parsed=false, port=null, user="")
            ("[2001:db8::1]:99999", {"host": "[2001:db8::1]:99999", "port": None, "user": "", "parsed": False}),
            ("[2001:db8::1]:0", {"host": "[2001:db8::1]:0", "port": None, "user": "", "parsed": False}),
            ("[2001:db8::1]:123456", {"host": "[2001:db8::1]:123456", "port": None, "user": "", "parsed": False}),
            ("root@[2001:db8::1]:99999", {"host": "root@[2001:db8::1]:99999", "port": None, "user": "", "parsed": False}),
            ("ssh -p 99999 root@198.51.100.5", {"host": "ssh -p 99999 root@198.51.100.5", "port": None, "user": "", "parsed": False}),
            ("ssh -p 0 root@198.51.100.5", {"host": "ssh -p 0 root@198.51.100.5", "port": None, "user": "", "parsed": False}),
            ("ssh -p99999 root@198.51.100.5", {"host": "ssh -p99999 root@198.51.100.5", "port": None, "user": "", "parsed": False}),
            ("ssh -p123456 root@198.51.100.5", {"host": "ssh -p123456 root@198.51.100.5", "port": None, "user": "", "parsed": False}),
            ("ssh root@198.51.100.5 -p", {"host": "ssh root@198.51.100.5 -p", "port": None, "user": "", "parsed": False}),
            ("ssh://198.51.100.5:0", {"host": "ssh://198.51.100.5:0", "port": None, "user": "", "parsed": False}),
            ("ssh://198.51.100.5:99999", {"host": "ssh://198.51.100.5:99999", "port": None, "user": "", "parsed": False}),
            ("sftp://ubuntu@198.51.100.5:0", {"host": "sftp://ubuntu@198.51.100.5:0", "port": None, "user": "", "parsed": False}),
            ("root@198.51.100.5:99999", {"host": "root@198.51.100.5:99999", "port": None, "user": "", "parsed": False}),
            ("198.51.100.5:123456", {"host": "198.51.100.5:123456", "port": None, "user": "", "parsed": False}),
            # Port 80 on ssh:// must be preserved (not stripped by http:// normalization)
            ("ssh://root@203.0.113.10:80", {"host": "203.0.113.10", "port": "80", "user": "root", "parsed": True}),
            # Trailing/leading spaces trigger parsed=true so input value gets cleaned
            ("198.51.100.5   ", {"host": "198.51.100.5", "port": None, "user": "", "parsed": True}),
            ("  198.51.100.5  ", {"host": "198.51.100.5", "port": None, "user": "", "parsed": True}),
            # Quotes only -> empty host
            ('""', {"host": "", "port": None, "user": "", "parsed": False}),
        ]
        got = _run_node(fn + "\nconst cases = %s;\nconsole.log(JSON.stringify(cases.map(([raw]) => parseSshTarget(raw))));\n" % json.dumps(cases))
        for (raw, want), actual in zip(cases, got):
            self.assertEqual(actual, want, "raw=%r" % raw)

        # Verify start(W) does NOT call N.add when typing '""' char-by-char and trims trailing spaces on paste
        script = _dom_harness("en") + r"""
const added = [];
const h = makeHost({ api: { add: (b) => { added.push(b); return Promise.resolve({ sid: "s1", state: { step: "starting", lines: [] } }); } } });
(async () => {
  ctx.window.KaskadNodeAdd.open(h, {});
  const d = h.getDlg();
  let a = d.body.querySelector('[data-nw-addr="1"]');
  a.dispatch("paste");
  a.value = "198.51.100.5   ";
  a.dispatch("input");
  const trimmedVal = d.body.querySelector('[data-nw-addr="1"]').value;
  ctx.window.KaskadNodeAdd.close();

  ctx.window.KaskadNodeAdd.open(h, {});
  const d2 = h.getDlg();
  let s = "";
  for (const ch of '""') {
    s += ch;
    const inp = d2.body.querySelector('[data-nw-addr="1"]');
    inp.value = s;
    inp.dispatch("input");
  }
  d2.foot.querySelectorAll("button")[0].click();
  await new Promise((r) => setTimeout(r, 20));
  const afterQuotes = {
    addedCount: added.length,
    val: d2.body.querySelector('[data-nw-addr="1"]').value,
    goDisabled: !!d2.foot.querySelectorAll("button")[0].disabled,
  };
  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ trimmedVal, afterQuotes }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["trimmedVal"], "198.51.100.5")
        self.assertEqual(res["afterQuotes"], {"addedCount": 0, "val": "", "goDisabled": True})

    def test_w1_finding3_step2_whynot_hides_reality_button_hint_when_expanded(self):
        """#37 Nitpick #3: Step 2 .nw-ready-hint uses nw.needDomTerms / nw.needDom when Customize (W.more) is expanded."""
        for lang in ("ru", "en"):
            script = _dom_harness(lang) + r"""
const stepState = { step: "what", phase: "what", host: "203.0.113.10", port: 22, auth: "password",
  facts: { os: "Debian 12", mem_mb: 2048, v4: ["203.0.113.10"], v6: ["2001:db8::10"],
    products: { goinstaller: null, goamnezia: null, govless: null }, ufw: {} } };
const h = makeHost({ api: { add: () => Promise.resolve({ sid: "s1", state: stepState }), state: () => new Promise(() => {}) } });
(async () => {
  ctx.window.KaskadNodeAdd.open(h, { again: { host: "203.0.113.10", port: 22 } });
  await new Promise((r) => setTimeout(r, 20));
  const d = h.getDlg();
  const hint = () => (d.body.querySelector(".nw-ready-hint") || {}).textContent || "";
  const collapsed = { hint: hint(), hasNoDomBtn: !!d.body.querySelector(".nw-nodomain") };

  // Expand Customize (W.more = true)
  const tuneBtn = d.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.tune"));
  tuneBtn.click();
  const expanded = { hint: hint(), hasNoDomBtn: !!d.body.querySelector(".nw-nodomain") };

  // Check terms while expanded -> should say nw.needDom (not nw.needDomGv)
  const termsChk = d.body.querySelectorAll("button").find((b) => b.getAttribute("role") === "checkbox" && b.textContent.includes("goAmnezia"));
  termsChk.click();
  const expandedTerms = hint();

  // Collapse back -> should say nw.needDomGv again
  const hideBtn = d.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.tuneHide"));
  hideBtn.click();
  const recollapsed = { hint: hint(), hasNoDomBtn: !!d.body.querySelector(".nw-nodomain") };

  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({
    collapsed, expanded, expandedTerms, recollapsed,
    want: {
      needDomTermsGv: fmt("nw.needDomTermsGv"),
      needDomTerms: fmt("nw.needDomTerms"),
      needDom: fmt("nw.needDom"),
      needDomGv: fmt("nw.needDomGv"),
    },
  }));
})();
"""
            res = _run_node(script)
            self.assertTrue(res["collapsed"]["hasNoDomBtn"], lang)
            self.assertEqual(res["collapsed"]["hint"], res["want"]["needDomTermsGv"], lang)
            self.assertFalse(res["expanded"]["hasNoDomBtn"], lang)
            self.assertEqual(res["expanded"]["hint"], res["want"]["needDomTerms"], lang)
            self.assertEqual(res["expandedTerms"], res["want"]["needDom"], lang)
            self.assertTrue(res["recollapsed"]["hasNoDomBtn"], lang)
            self.assertEqual(res["recollapsed"]["hint"], res["want"]["needDomGv"], lang)

    def test_w1_finding4_step1_error_banner_restores_focus_to_pw_and_addr(self):
        """#37 Nitpick #4: Empty password submit and N.add error restore focus to live pw / addr inputs."""
        script = _dom_harness("en") + r"""
let failAdd = true;
const h = makeHost({
  phone: false,
  api: {
    add: () => failAdd
      ? Promise.reject(new Error("Invalid host"))
      : Promise.resolve({ sid: "s1", state: { step: "password", phase: "login", host: "203.0.113.10", port: 22, fp: "SHA256:" + "A".repeat(43), lines: [] } }),
    state: () => new Promise(() => {}),
  },
});
(async () => {
  ctx.window.KaskadNodeAdd.open(h, {});
  await new Promise((r) => setTimeout(r, 45));
  const d = h.getDlg();
  const a1 = d.body.querySelector('[data-nw-addr="1"]');
  a1.value = "bad host";
  a1.dispatch("input");
  // Blur to footer button before clicking Next
  d.foot.querySelectorAll("button")[0].focus();
  d.foot.querySelectorAll("button")[0].click();
  await new Promise((r) => setTimeout(r, 45));
  const addrFocusedAfterErr = ctx.document.activeElement === d.body.querySelector('[data-nw-addr="1"]');

  // Now proceed to password step
  failAdd = false;
  const a2 = d.body.querySelector('[data-nw-addr="1"]');
  a2.value = "203.0.113.10";
  a2.dispatch("input");
  d.foot.querySelectorAll("button")[0].click();
  await new Promise((r) => setTimeout(r, 45));
  const pw1 = d.body.querySelector('[data-nw-pw="1"]');
  const pwInitialFocus = ctx.document.activeElement === pw1;

  // Move focus to Next button, submit empty password (1st time -> replaceChildren adds W.err)
  const sendBtn1 = d.foot.querySelectorAll("button")[1];
  sendBtn1.focus();
  sendBtn1.click();
  await new Promise((r) => setTimeout(r, 45));
  const pw2 = d.body.querySelector('[data-nw-pw="1"]');
  const pwFocusAfterEmpty1 = ctx.document.activeElement === pw2;

  // Move focus to Next button, submit empty password (2nd time -> same W.err, NODE-STILL keeps DOM)
  const sendBtn2 = d.foot.querySelectorAll("button")[1];
  sendBtn2.focus();
  sendBtn2.click();
  await new Promise((r) => setTimeout(r, 45));
  const pw3 = d.body.querySelector('[data-nw-pw="1"]');
  const pwFocusAfterEmpty2 = ctx.document.activeElement === pw3 && pw3 === pw2;

  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ addrFocusedAfterErr, pwInitialFocus, pwFocusAfterEmpty1, pwFocusAfterEmpty2 }));
})();
"""
        res = _run_node(script)
        self.assertTrue(res["addrFocusedAfterErr"])
        self.assertTrue(res["pwInitialFocus"])
        self.assertTrue(res["pwFocusAfterEmpty1"])
        self.assertTrue(res["pwFocusAfterEmpty2"])

    def test_node_still_closure_safety_and_port_kv_sync(self):
        """NODE-STILL never retains stale port value, stale step3 restart port, stale support copy payload, or stale dropBtn record."""
        script = _dom_harness("en") + r"""
// 1) Port input _kv sync: manual 2222 -> paste ssh -p 22 -> screen port input MUST show "22"
const h1 = makeHost();
ctx.window.KaskadNodeAdd.open(h1, {});
const d1 = h1.getDlg();
const otherBtn = d1.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.other"));
otherBtn.click();
const getPort = () => d1.body.querySelectorAll("input").find((x) => x.getAttribute("aria-label") === fmt("nw.port"));
const pInp = getPort();
pInp.value = "2222";
pInp.dispatch("input");
const aInp = d1.body.querySelector('[data-nw-addr="1"]');
aInp.dispatch("paste");
aInp.value = "ssh -p 22 root@203.0.113.10";
aInp.dispatch("input");
const portAfterReset = getPort().value;
ctx.window.KaskadNodeAdd.close();

// 2) step3 restart button & support copyBtn under NODE-STILL across poll updates
let nodeVer = 1;
const copied = [];
const added = [];
const h2 = makeHost({
  api: {
    list: () => Promise.resolve({
      kaskad_v6: true,
      nodes: [{
        id: "n-abcd1234", host: "203.0.113.50", step: "failed", state: "failed",
        code: "E_INSTALL", text: "Install failed", restart: true, running: true,
        port: nodeVer === 1 ? 22 : 2222,
        support: nodeVer === 1 ? "diag-v1" : "diag-v2",
        products: [], exits: [],
        ring: { stage: 2, stage_part: 0.4, error: true, fact: "" },
      }],
    }),
    add: (b) => { added.push(b); return Promise.resolve({ sid: "s2", state: { step: "starting", lines: [] } }); },
  },
});
// Override copyBtn to record copied value
h2.U.copyBtn = (val, label) => {
  const b = mkEl("button", { class: "ga-btn", text: label });
  b.addEventListener("click", () => copied.push(typeof val === "function" ? val() : val));
  return b;
};

// 3) dropBtn reads live record & uses _still
const dropped = [];
let stateVer = 1;
let resolvePoll;
const h3 = makeHost({
  api: {
    add: () => Promise.resolve({
      sid: "s3",
      state: { step: "refused", phase: "fp", host: "203.0.113.99", port: 22, code: "E_NODE_PRESENT", record: "n-11111111", text: "Already exists", lines: [] },
    }),
  },
});
h3.delNode = async (id) => { dropped.push(id); return false; };

(async () => {
  // Run test 2 with fast poll timer
  const realSetTimeout = ctx.setTimeout;
  ctx.setTimeout = (fn, ms) => realSetTimeout(fn, ms >= 1000 ? 25 : ms);
  ctx.window.KaskadNodeAdd.open(h2, { node: "n-abcd1234", host: "203.0.113.50" });
  await new Promise((r) => realSetTimeout(r, 15));
  nodeVer = 2;
  await new Promise((r) => realSetTimeout(r, 45));
  const d2 = h2.getDlg();
  const copyBtn = d2.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.copySupport"));
  const restartBtn = d2.body.querySelectorAll("button").find((b) => b.textContent === fmt("nd.restart"));
  copyBtn.click();
  restartBtn.click();
  await new Promise((r) => realSetTimeout(r, 20));
  ctx.window.KaskadNodeAdd.close();
  ctx.setTimeout = realSetTimeout;

  // Run test 3: verify dropBtn uses record id
  ctx.window.KaskadNodeAdd.open(h3, { again: { host: "203.0.113.99", port: 22 } });
  await new Promise((r) => realSetTimeout(r, 20));
  const d3 = h3.getDlg();
  const delBtn = d3.body.querySelectorAll("button").find((b) => b.textContent === fmt("nd.del"));
  const delStill = delBtn ? delBtn._still : null;
  delBtn.click();
  await new Promise((r) => realSetTimeout(r, 20));
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ portAfterReset, copied, added, dropped, delStill }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["portAfterReset"], "22")
        self.assertEqual(res["copied"], ["diag-v2"])
        self.assertEqual(res["added"], [{"host": "203.0.113.50", "port": 2222, "auth": "password"}])
        self.assertEqual(res["dropped"], ["n-11111111"])
        self.assertEqual(res["delStill"], "n-11111111")

    def test_async_races_orphan_cancel_pw_double_click_stale_poll_and_concurrent_step3(self):
        """Async races: closing mid-N.add cancels orphan sid; double-click password guarded;
        stale poll never rolls back W.st; concurrent pollNode/showAccess/toggleDockerLock/retryDoneNode stay safe."""
        script = _dom_harness("en") + r"""
// 1) Close dialog while N.add is in flight -> cancels orphaned sid on resolution
let resAdd;
const cancelled = [];
const h1 = makeHost({
  api: {
    add: () => new Promise((r) => { resAdd = r; }),
    cancel: (b) => { cancelled.push(b); return Promise.resolve({ ok: true }); },
  },
});

// 2) Double-click password Next while N.password is pending -> never fires empty password error
let resPw;
const pwCalls = [];
const h2 = makeHost({
  api: {
    add: () => Promise.resolve({ sid: "s-pw", state: { step: "password", phase: "login", host: "203.0.113.10", port: 22, updated: 2, lines: [] } }),
    state: () => new Promise(() => {}),
    password: (body) => { pwCalls.push(body); return new Promise((r) => { resPw = r; }); },
  },
});

// 3) Stale poll(W) response with lower updated does NOT roll back newer W.st from answer(W)
let resPoll;
const h3 = makeHost({
  api: {
    add: () => Promise.resolve({ sid: "s-ord", state: { step: "fp", phase: "fp", host: "203.0.113.10", port: 22, fp: "SHA256:" + "A".repeat(43), updated: 3, lines: [] } }),
    state: () => new Promise((r) => { resPoll = r; }),
    answer: () => Promise.resolve({ state: { step: "password", phase: "login", host: "203.0.113.10", port: 22, fp: "SHA256:" + "A".repeat(43), updated: 5, lines: [] } }),
  },
});

// 4) Concurrent Step 3: pollNode vs showAccess vs toggleDockerLock vs retryDoneNode + network errors
let resAccess, rejAccess, resLock, rejLock, resRetry, resList;
let accessCalls = 0, lockCalls = 0;
let listCall = 0;
const h4 = makeHost({
  exits: [
    { id: "e1", name: "AWG · 203.0.113.10", usable: false, pstate: "off" },
    { id: "e2", name: "AWG · 2001:db8::10", usable: true, pstate: "ok" },
  ],
  api: {
    list: () => {
      listCall += 1;
      const doc = {
        kaskad_v6: true,
        nodes: [{
          id: "n-99990001", host: "203.0.113.10", step: "done", state: "ready",
          code: "E_LEGS_SOME", managed: true, running: false, has_xui_access: true,
          docker_user_lock: false, products: [{ id: "goamnezia" }, { id: "govless" }],
          exits: [{ id: "e1", family: 4, where: "AWG · 203.0.113.10" }, { id: "e2", family: 6, where: "AWG · 2001:db8::10" }],
          ring: { stage: 5, stage_part: 1, error: false, fact: "" },
        }],
      };
      if (listCall === 2) return new Promise((r) => { resList = () => r(doc); });
      return Promise.resolve(doc);
    },
    access: () => { accessCalls += 1; return new Promise((res, rej) => { resAccess = res; rejAccess = rej; }); },
    label: () => { lockCalls += 1; return new Promise((res, rej) => { resLock = res; rejLock = rej; }); },
    retry: () => new Promise((res) => { resRetry = res; }),
  },
});

(async () => {
  // Test 1
  ctx.window.KaskadNodeAdd.open(h1, { again: { host: "203.0.113.10", port: 22 } });
  ctx.window.KaskadNodeAdd.close();
  resAdd({ sid: "s-orphan", state: { step: "starting", lines: [] } });
  await new Promise((r) => setTimeout(r, 15));

  // Test 2
  ctx.window.KaskadNodeAdd.open(h2, { again: { host: "203.0.113.10", port: 22 } });
  await new Promise((r) => setTimeout(r, 15));
  const d2 = h2.getDlg();
  const pw = d2.body.querySelector('[data-nw-pw="1"]');
  pw.value = "secret123";
  d2.foot.querySelectorAll("button")[1].click();
  // Second click immediately while pending
  d2.foot.querySelectorAll("button")[1].click();
  const pwErrWhileBusy = d2.body.querySelectorAll(".gx-al--danger").map((x) => x.text());
  resPw({ state: { step: "probe", phase: "login", host: "203.0.113.10", port: 22, updated: 3, lines: [] } });
  await new Promise((r) => setTimeout(r, 15));
  ctx.window.KaskadNodeAdd.close();

  // Test 3
  ctx.window.KaskadNodeAdd.open(h3, { again: { host: "203.0.113.10", port: 22 } });
  await new Promise((r) => setTimeout(r, 15));
  const d3 = h3.getDlg();
  // Answer fp -> advances to password (updated: 5)
  d3.foot.querySelectorAll("button")[1].click();
  await new Promise((r) => setTimeout(r, 15));
  const stepAfterAnswer = !!d3.body.querySelector('[data-nw-pw="1"]');
  // Now older in-flight poll resolves with updated: 4, step: "fp" -> MUST NOT roll back!
  resPoll({ state: { step: "fp", phase: "fp", host: "203.0.113.10", port: 22, fp: "SHA256:" + "A".repeat(43), updated: 4, lines: [] } });
  await new Promise((r) => setTimeout(r, 15));
  const stillPasswordAfterStalePoll = !!d3.body.querySelector('[data-nw-pw="1"]');
  ctx.window.KaskadNodeAdd.close();

  // Test 4
  ctx.window.KaskadNodeAdd.open(h4, { node: "n-99990001", host: "203.0.113.10" });
  await new Promise((r) => setTimeout(r, 20));
  const d4 = h4.getDlg();

  // 4a) showAccess double-click + network error recovery
  const revBtn = d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.xuiReveal"));
  revBtn.click();
  const revBusy = d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.xuiReveal"));
  const revDisabledWhileBusy = !!revBusy.disabled;
  revBusy.click();
  rejAccess(new Error("net err"));
  await new Promise((r) => setTimeout(r, 15));
  const revRecovered = !d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.xuiReveal")).disabled;

  // 4b) Start retryDoneNode AND concurrent showAccess -> retryDoneNode must NOT abort showAccess!
  const retryBtn = d4.body.querySelector(".gx-al--warning").querySelectorAll("button")[0];
  retryBtn.click();
  d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.xuiReveal")).click();
  resAccess({ ok: true, shown: true, xui: { url: "https://x:2096/p/", username: "admin", password: "pw1" }, lines: [] });
  await new Promise((r) => setTimeout(r, 15));
  const hasXuiAfterConcurrentRetry = d4.body.text().includes("https://x:2096/p/");

  // 4c) Finish retryDoneNode -> triggers pollNode (listCall === 2, deferred). While listCall 2 is in flight, toggleDockerLock succeeds!
  resRetry({ ok: true });
  await new Promise((r) => setTimeout(r, 15));
  const lockBtn = d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.dockerLockEnable"));
  lockBtn.click();
  resLock({ ok: true, node: { docker_user_lock: true, docker_user_ports: [443] } });
  await new Promise((r) => setTimeout(r, 15));
  // Now the earlier stale N.list() (docker_user_lock: false) resolves -> MUST NOT revert lock OR wipe W.xui!
  if (resList) resList();
  await new Promise((r) => setTimeout(r, 15));
  const lockKeptAfterStalePoll = !!d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.dockerLockDisable"));
  const xuiKeptAfterPoll = d4.body.text().includes("https://x:2096/p/");

  // 4d) toggleDockerLock network error recovery -> button must re-enable
  d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.dockerLockDisable")).click();
  rejLock(new Error("lock net err"));
  await new Promise((r) => setTimeout(r, 15));
  const lockRecovered = !d4.body.querySelectorAll("button").find((b) => b.textContent === fmt("nw.dockerLockDisable")).disabled;

  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({
    cancelled, pwCalls, pwErrWhileBusy, stepAfterAnswer, stillPasswordAfterStalePoll,
    accessCalls, revDisabledWhileBusy, revRecovered, hasXuiAfterConcurrentRetry,
    lockKeptAfterStalePoll, xuiKeptAfterPoll, lockRecovered,
  }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["cancelled"], [{"sid": "s-orphan"}])
        self.assertEqual(res["pwCalls"], ["s-pw\nsecret123"])
        self.assertEqual(res["pwErrWhileBusy"], [])
        self.assertTrue(res["stepAfterAnswer"])
        self.assertTrue(res["stillPasswordAfterStalePoll"])
        self.assertEqual(res["accessCalls"], 2)  # 1st failed (double-click ignored), 2nd succeeded
        self.assertTrue(res["revDisabledWhileBusy"])
        self.assertTrue(res["revRecovered"])
        self.assertTrue(res["hasXuiAfterConcurrentRetry"])
        self.assertTrue(res["lockKeptAfterStalePoll"])
        self.assertTrue(res["xuiKeptAfterPoll"])
        self.assertTrue(res["lockRecovered"])

    def test_setup_wizard_node_ux_row_partial_legs_restart_k6_and_retry_guard(self):
        """Quick Start Wizard nodeUxRow handles restart+halted, partial-legs retry, kaskad_v6 dedup, 0/N, ready-no-exits, and nodeSig."""
        src = _read("setup/setup.js")
        parts = "\n".join([
            jsparts.const(src, "nodeSig"),
            jsparts.const(src, "nodeRetrying"),
            jsparts.const(src, "ND_GOING"),
            jsparts.const(src, "nodeBad"),
            jsparts.function(src, "nodeUxRow"),
        ])
        script = r"""
const arr = (v) => (Array.isArray(v) ? v : []);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const tn = (k, n) => k + ":" + n;
const S = { res: { nodes: { kaskad_v6: true } } };
const calls = [], reloads = [], toasts = [];
let resRetry;
const NODE_API = {
  retry: (id) => {
    calls.push(["retry", id]);
    return new Promise((res) => { resRetry = res; });
  },
};
const reload = (what) => reloads.push(what);
const toast = (m) => toasts.push(m);
const render = () => {};
const openNodeWin = (o) => calls.push(["win", o]);
%s
(async () => {
  // 1) restart===true AND halted===true -> MUST openNodeWin({again}), NOT NODE_API.retry
  const rRestart = nodeUxRow({ id: "n-1", host: "192.0.2.1", port: 2222, state: "failed", halted: true, restart: true, exits: [], products: [], text: "failed" }, { exits: [] });
  rRestart.retry();

  // 2) Partial legs (2 IPv4 down + 2 IPv6 up) with kaskad_v6=true -> offers retry + double-click guarded + reloads nodes & exits
  const nPart = {
    id: "n-2", host: "192.0.2.2", port: 22, state: "ready", code: "E_LEGS_SOME", running: false, halted: false, products: [],
    exits: [{ id: "e1", family: 4, addr: "192.0.2.2" }, { id: "e2", family: 6, addr: "2001:db8::2" }],
  };
  const dPart = { exits: [{ id: "e1", usable: false, health: "off" }, { id: "e2", usable: true, health: "ok" }] };
  const rPart = nodeUxRow(nPart, dPart);
  const p = rPart.retry();
  // Second click while retrying is ignored, and re-rendering row shows busy state
  rPart.retry();
  const rPartBusy = nodeUxRow(nPart, dPart);
  resRetry({ ok: true });
  await p;
  const rPartAfter = nodeUxRow(nPart, dPart);

  // 3) kaskad_v6=false with ONLY IPv6 down -> NO retry button; with IPv4 down -> HAS retry button
  S.res.nodes.kaskad_v6 = false;
  const dV6Down = { exits: [{ id: "e1", usable: true, health: "ok" }, { id: "e2", usable: false, health: "off" }] };
  const rK6OnlyV6 = nodeUxRow(nPart, dV6Down);
  const rK6V4Down = nodeUxRow(nPart, dPart);

  // 4) 0/2 down -> offers retry
  S.res.nodes.kaskad_v6 = true;
  const rZero = nodeUxRow(nPart, { exits: [{ id: "e1", usable: false, health: "off" }, { id: "e2", usable: false, health: "off" }] });

  // 5) Ready node with exits waiting for pool vs ready node with no exits -> NOT "installing..."
  const rWaitPool = nodeUxRow(nPart, { exits: [] });
  const rNoExits = nodeUxRow({ id: "n-3", host: "192.0.2.3", state: "ready", code: "E_LEGS_SOME", running: false, halted: false, exits: [], products: [] }, { exits: [] });

  // 6) nodeSig changes when code changes E_LEGS_SOME -> null
  const sig1 = nodeSig([nPart]);
  const sig2 = nodeSig([Object.assign({}, nPart, { code: null })]);

  console.log(JSON.stringify({
    restartText: rRestart.retryText,
    calls,
    reloads,
    partHasRetry: !!rPart.retry,
    partBusy: rPartBusy.busy || "",
    partAfterBusy: rPartAfter.busy || "",
    k6OnlyV6Retry: !!rK6OnlyV6.retry,
    k6V4DownRetry: !!rK6V4Down.retry,
    zero: [rZero.status, rZero.statusText, !!rZero.retry],
    waitPool: [rWaitPool.status, rWaitPool.statusText],
    noExits: [rNoExits.status, rNoExits.statusText, !!rNoExits.retry],
    sigChanged: sig1 !== sig2,
  }));
})();
""" % parts
        res = _run_node(script)
        self.assertEqual(res["restartText"], "nd.restart")
        self.assertEqual(res["calls"], [["win", {"again": {"host": "192.0.2.1", "port": 2222}}], ["retry", "n-2"]])
        self.assertEqual(res["reloads"], ["nodes", "exits"])
        self.assertTrue(res["partHasRetry"])
        self.assertEqual(res["partBusy"], "ex.nodeCheck")
        self.assertEqual(res["partAfterBusy"], "")
        self.assertFalse(res["k6OnlyV6Retry"])
        self.assertTrue(res["k6V4DownRetry"])
        self.assertEqual(res["zero"], ["err", "ex.nodeDown", True])
        self.assertEqual(res["waitPool"], ["wait", "ex.nodeCheck"])
        self.assertEqual(res["noExits"], ["err", "ex.nodeDown", True])
        self.assertTrue(res["sigChanged"])

    def test_app_js_ndretry_nddel_ndsub_and_ndhdrsync_races_and_cleanup(self):
        """Panel app.js: ndRetry double-click & stuck-error ND_PURGE cleanup; ndDel guard;
        ndSub ignores ND_XDEL_IDS/unknown/nodata/disabled; ndHdrSync prunes ND_OPEN & ND_COMPAT_HEALED."""
        app = _read("app.js")
        parts = "\n".join([
            jsparts.const(app, "ND_OPEN"),
            jsparts.const(app, "ND_PURGE"),
            jsparts.const(app, "ndPurgeOf"),
            jsparts.const(app, "ND_DELETING"),
            jsparts.const(app, "ND_RETRYING"),
            jsparts.const(app, "ndDeleting"),
            jsparts.const(app, "ND_XDEL_IDS"),
            jsparts.const(app, "ND_COMPAT_HEALED"),
            jsparts.const(app, "ndLabelable"),
            jsparts.const(app, "ndWord"),
            jsparts.const(app, "ndWhy"),
            jsparts.const(app, "ndCodeShown"),
            jsparts.const(app, "ndCanProbe"),
            jsparts.function(app, "ndRetry"),
            jsparts.function(app, "ndDel"),
            jsparts.function(app, "ndSub"),
            jsparts.function(app, "ndHdrSync"),
        ])
        script = r"""
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const SM = () => false;
const U = {
  al: (tone, title, text, o) => ({ u: "al", tone, title, text, btns: (o && o.btns) || [] }),
  p: (x) => ({ u: "p", x }),
  list: (items) => ({ u: "list", items }),
  chip: (x, tone) => ({ u: "chip", x, tone }),
  kv: (rows) => ({ u: "kv", rows }),
  btn: (label, kind, fn) => { const b = { u: "btn", label, fn, disabled: false, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } }; return b; },
  copyBtn: (val, label) => ({ u: "copy", val, label }),
  btns: (xs) => ({ u: "btns", xs: xs.filter(Boolean) }),
};
let retryCalls = 0, rejRetry, delCalls = 0;
const errs = [], loads = [];
const API = {
  nodes: {
    retry: () => { retryCalls += 1; return new Promise((_r, rej) => { rejRetry = rej; }); },
    del: async () => { delCalls += 1; return { purging: false }; },
  },
};
const showError = (e) => errs.push(e.message);
const loadAll = (xs) => loads.push(xs);
const scheduleRefresh = () => {};
const toast = () => {};
const noticeDialog = () => {};
const ndDelChoice = async () => "purge";
const ndPurgedNotice = () => {};
const ndBad = (n) => !!n.halted;
const ndCanAdd = () => false;
const exRowSt = (r) => ({ w: r.usable ? "ok" : "bad", dot: r.usable ? "on" : "bad" });
const exNameOf = (r) => r.name;
const exTypeText = () => "";
const exIpWord = () => "";
let LIVE = { all: 0, live: 0, rows: [] };
const ndLive = () => LIVE;
let NODES = { nodes: [], v6no: false };
const nodesData = () => NODES;
const ndHdrSeen = new Map(), ndHdrDone = new Map(), ndHdrFail = new Map();
const ndMemFresh = () => ({ w: [], h: [], a: [] });
const ndMemSave = () => {};
const ndOp = () => "";
const ndFailSig = () => "";
const ndWinSeen = () => {};
const ndHdrArm = () => {};
%s
(async () => {
  // 1) ndRetry double-click guard & ND_PURGE cleanup when stuck retry fails
  const stuck = { id: "n-stuck", host: "192.0.2.1", state: "stuck", halted: true, exits: [], left: [], kept: [], products: [] };
  const p1 = ndRetry(stuck);
  const p2 = ndRetry(stuck);  // blocked by ND_RETRYING
  const subWhileRetrying = ndSub(stuck);
  const retryBtnBusy = subWhileRetrying.find((x) => x.u === "al").btns[0];
  rejRetry(new Error("boom"));
  await Promise.all([p1, p2]);
  const purgeCleanedAfterErr = !ND_PURGE.has("n-stuck");
  const retryingCleanedAfterErr = !ND_RETRYING.has("n-stuck");

  // 2) ndDel with purge returning {purging:false} cleans up ND_PURGE
  const nDel = { id: "n-del", host: "192.0.2.2", state: "ready", exits: [] };
  await ndDel(nDel);
  const delPurgeCleaned = !ND_PURGE.has("n-del");

  // 3) ndSub excludes ND_XDEL_IDS, state=unknown, state=nodata, enabled=false from partial-legs banner
  const nReady = {
    id: "n-ok", host: "192.0.2.3", state: "ready", running: false, halted: false, managed: true,
    exits: [{ id: "e1", where: "AWG v4" }, { id: "e2", where: "VLESS v4" }, { id: "e3", where: "AWG v6" }, { id: "e4", where: "VLESS v6" }, { id: "e5", where: "AWG2" }],
    left: [], kept: [], products: [],
  };
  ND_XDEL_IDS.add("e2");
  LIVE = {
    all: 5, live: 1,
    rows: [
      { id: "e1", name: "AWG v4", usable: true, state: "alive", pstate: "ok", enabled: true },
      { id: "e2", name: "VLESS v4", usable: false, state: "dead", pstate: "off", enabled: true },     // being deleted
      { id: "e3", name: "AWG v6", usable: false, state: "unknown", enabled: true },                   // newly added, unchecked
      { id: "e4", name: "VLESS v6", usable: false, state: "nodata", enabled: true },                  // no data yet
      { id: "e5", name: "AWG2", usable: false, state: "dead", pstate: "off", enabled: false },        // user disabled
    ],
  };
  const subClean = ndSub(nReady);
  const warnAlerts = subClean.filter((x) => x.u === "al" && x.tone === "warning");
  const e2Chip = subClean.find((x) => x.u === "list").items[1].chips[0].x;
  ND_XDEL_IDS.delete("e2");

  // 4) ndHdrSync prunes deleted IDs from ND_OPEN & ND_COMPAT_HEALED, and clears confirmed compatHealed
  ND_OPEN.add("n-live");
  ND_OPEN.add("n-gone");
  ND_COMPAT_HEALED.add("n-live");
  ND_COMPAT_HEALED.add("n-gone");
  ND_COMPAT_HEALED.add("n-unconfirmed");
  ndHdrSync({
    nodes: [
      { id: "n-live", compatHealed: true, halted: false, state: "ready" },
      { id: "n-unconfirmed", compatHealed: false, halted: false, state: "ready" },
    ],
  });

  console.log(JSON.stringify({
    retryCalls,
    retryBtnDisabled: retryBtnBusy.disabled,
    retryBtnAriaBusy: retryBtnBusy.attrs["aria-busy"],
    purgeCleanedAfterErr,
    retryingCleanedAfterErr,
    delCalls,
    delPurgeCleaned,
    warnCount: warnAlerts.length,
    e2Chip,
    ndOpen: [...ND_OPEN],
    ndCompatHealed: [...ND_COMPAT_HEALED],
  }));
})();
""" % parts
        res = _run_node(script)
        self.assertEqual(res["retryCalls"], 1)
        self.assertTrue(res["retryBtnDisabled"])
        self.assertEqual(res["retryBtnAriaBusy"], "true")
        self.assertTrue(res["purgeCleanedAfterErr"])
        self.assertTrue(res["retryingCleanedAfterErr"])
        self.assertEqual(res["delCalls"], 1)
        self.assertTrue(res["delPurgeCleaned"])
        self.assertEqual(res["warnCount"], 0)
        self.assertEqual(res["e2Chip"], "nd.purgingW")
        self.assertEqual(res["ndOpen"], ["n-live"])
        self.assertEqual(res["ndCompatHealed"], ["n-unconfirmed"])

    def test_strict_csp_no_inline_style_attributes(self):
        """None of the modified static JS files introduce inline style= attributes."""
        for rel in ("pages/nodes.js", "setup/setup.js", "setup/nodes-host.js"):
            self.assertIsNone(re.search(r'style\s*=\s*["\']', _read(rel)), rel)


if __name__ == "__main__":
    unittest.main()
