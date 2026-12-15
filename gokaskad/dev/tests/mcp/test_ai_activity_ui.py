"""Offline checks of concurrent popup requests against a simulated panel API."""
# k3-select: files=lib/kaskad/panel/static/ai-popup*,lib/kaskad/ai/operations.py
from pathlib import Path
import shutil
import subprocess
import unittest

from tests import jsparts


@unittest.skipUnless(shutil.which("node"), "node")
class TestAiActivityUI(unittest.TestCase):
    def test_stop_late_reply_and_confirmation(self):
        src = (Path(__file__).resolve().parents[2] / "lib/kaskad/panel/static/ai-popup.js").read_text(encoding="utf-8")
        js = "\n".join(jsparts.function(src, name) for name in (
            "appendMessageBubble", "runningStatus", "chatRequest", "sendPrompt",
        ))
        js += r"""
const assert = require("assert").strict;
const timers = new Set();
const setTimeout = fn => { timers.add(fn); return fn; }, clearTimeout = fn => timers.delete(fn);
let now = 1;
Date.now = () => now;
async function tick() {
  now += 3000;
  const batch = [...timers];
  timers.clear();
  for (const fn of batch) await fn();
}
function mk(tag, attrs={}, children=[]) {
  const el = {
    className: attrs.class || "", textContent: attrs.text || "", hidden: !!attrs.hidden,
    dataset: {}, children: [], isConnected: true,
    get lastElementChild() { return this.children.at(-1); },
    addEventListener(type, fn) { this[type] = fn; },
    appendChild(node) { this.children.push(node); node.parentNode=this; return node; },
    insertBefore(node,ref) {
      if (!ref) return this.appendChild(node);
      this.children.splice(this.children.indexOf(ref),0,node);
      node.parentNode=this;
    },
    replaceChildren(...nodes) {
      this.children.forEach(child=>child.parentNode=null);
      this.children=[];
      nodes.forEach(n=>this.appendChild(n));
    },
    replaceWith(node) {
      const p=this.parentNode;
      p.replaceChildren(...p.children.map(n=>n===this ? node : n));
    },
    remove() { if (this.parentNode) this.parentNode.replaceChildren(...this.parentNode.children.filter(n=>n!==this)); },
    querySelector(sel) {
      for (const child of this.children) {
        if (child.className.split(" ").includes(sel.slice(1))) return child;
        const found=child.querySelector(sel);
        if (found) return found;
      }
    },
  };
  children.filter(Boolean).forEach(n=>el.appendChild(n));
  return el;
}
const noop=()=>{}, tr=k=>k, isMobileViewport=()=>true, isAuthenticatedPanel=()=>true,
      currentPageContext=noop, showQuick=noop, briefList=noop, dispatchEvent=noop,
      openTerminal=noop, detectLang=()=>"en", currentActiveMode=noop, showModeAccess=noop,
      renderAnswer=(node,t)=>node.textContent=t, humanizeTraceLabel=noop, dictation=null;
const window={crypto:require("crypto").webcrypto, dispatchEvent}, document={}, CustomEvent=class {};
const STATE={open:true, session:1}, DOM={msgs:mk("div"), busy:mk("div"), sendBtn:{}, commands:{hide:noop}};
const pending=[], stops=[];
const id="a".repeat(24), other="b".repeat(24);
let watch={ok:true,run_id:id,phase:"tool",terminal:[{lines:[
  {kind:"command",text:"echo DEMO"}, {kind:"action",text:"hidden"},
  ...Array.from({length:12},(_,i)=>({kind:"stdout",text:"DEMO "+(i+1)}))
]}]};
const journal={ok:true,runs:[],events:[]};
async function apiJson(method,path,body) {
  if (method==="GET") return path.includes("?watch=") ? watch : journal;
  if (body.action==="stop") { stops.push(body.id); return {ok:true}; }
  return new Promise(resolve=>pending.push({body,resolve}));
}
const text = node=>node.querySelector(".w2-ai-msg__text").textContent;
let completed=false;
process.on("beforeExit",()=>assert(completed, "test did not finish"));
(async ()=>{
  const first=sendPrompt("task");
  await tick();
  const lines=DOM.msgs.querySelector(".w2-ai-live-lines").textContent;
  assert(lines.startsWith("$ echo DEMO\n") && lines.endsWith("DEMO 12") && !lines.includes("hidden"));
  await DOM.busy.querySelector(".w2-ai-stop").click();
  assert.deepEqual(stops,[id]);
  watch={ok:true};
  await tick();
  assert(DOM.sendBtn.disabled, "watch disappearance alone cannot unlock chat");
  journal.events=[{channel:"web",run:other,state:"stopped"}];
  await tick();
  assert(DOM.sendBtn.disabled);
  journal.events[0].run=id;
  journal.runs=[{id}];
  await tick();
  assert(DOM.sendBtn.disabled);
  journal.runs=[];
  await tick();
  assert(!DOM.sendBtn.disabled && DOM.busy.hidden);
  assert.equal(text(DOM.msgs.lastElementChild),"aip.awaitReply");
  const second=sendPrompt("second");
  watch={ok:true,run_id:other};
  await tick();
  pending[0].resolve({ok:true,reply:"late success"});
  await first;
  assert.equal(text(DOM.msgs.children[1]),"late success");
  assert(DOM.sendBtn.disabled && !DOM.busy.hidden);
  pending[1].resolve({ok:true,reply:"approval",confirm_card:{cid:"demo"}});
  await second;
  const card=DOM.msgs.querySelector(".w2-ai-confirm");
  const confirmation=card.querySelector(".w2-ai-cbtn--ok").click();
  assert(!DOM.msgs.lastElementChild.querySelector(".w2-ai-outcome"));
  await tick();
  const third=sendPrompt("third");
  assert.notEqual(pending[2].body.watch,pending[3].body.watch);
  await card.querySelector(".w2-ai-stop").click();
  assert.deepEqual(stops,[id,other]);
  STATE.open=false;
  pending[2].resolve({ok:true,reply:"confirmed"});
  await confirmation;
  STATE.open=true;
  assert(!DOM.msgs.querySelector(".w2-ai-confirm"));
  assert.equal(text(DOM.msgs.lastElementChild),"confirmed");
  assert(!DOM.busy.hidden && DOM.sendBtn.disabled);
  pending[3].resolve({ok:true,reply:"new",confirm_card:{cid:"new"}});
  await third;
  const old=DOM.msgs.querySelector(".w2-ai-cbtn--ok").click();
  STATE.session++;
  DOM.msgs.replaceChildren();
  pending[4].resolve({ok:true,reply:"previous session"});
  await old;
  assert.equal(DOM.msgs.children.length,0);
  assert.equal(pending.length,5);
  assert.equal(timers.size,0);
  completed=true;
})().catch(e=>{console.error(e); process.exitCode=1;});
"""
        subprocess.run(["node", "-"], input=js, text=True, check=True, timeout=10)
