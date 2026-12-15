"""T-3318-recheck-fix2 №3 (REV-3318-recheck-fix №3): a write of a key of an exit whose answer never came — xray restarted
inside the request (the panel on the domain sits behind it: a key above others, a move between the roles, a key while
a restart is owed) and cut the connection of the panel; the change is on the node already. The panel said «Нет связи с
панелью… повторите», and a repeat got 404 or «список изменился».

* ``Kit.confirmAction`` (``o.applied``): after ``err.net`` — pauses (``Kit.appliedAfterCut``), the fresh data asked; the
  change there — ``onDone(null, "applied")``, no error; not there — the error of before with «Повторить»; a cut again —
  the next pause; no ``o.applied`` — as before;
* «Удалить ключ» (app.js ``exitDelCA``: the key not in the fresh list), «Перенести» / «Добавить выход…» / «Убрать из
  группы» (pages/exits-groups.js ``movedTo``: the exit in the group of the target), «Добавить» of a key (the dialog of
  app.js and the form of ux.js: the preview of the same text — its keys in the pool, ``keysInPool``);
* the words RU and EN («проверяю, применилось ли…», «Изменение применилось: связь прерывалась на перезапуске шлюза…»)."""

import os
import re
import shutil
import unittest

from tests import jsparts
from tests.test_333d_ux import prelude, run_node as ux_node
from tests.test_panel_kit_s1 import run_node, scope
from tests.test_r15_view import STUBS

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


@unittest.skipUnless(HAS_NODE, "no node")
class ConfirmActionCutTest(unittest.TestCase):
    def test_a_cut_write_that_applied(self):
        out = run_node(scope() + r"""
DICT["err.net"] = "Нет связи с панелью. Проверьте туннель или сеть и повторите.";
const NET = { status: 0, code: "net", message: "Нет связи с панелью. Проверьте туннель или сеть и повторите." };
const make = (applied, log) => Kit.confirmAction({ label: "Удалить ключ", del: true, readRev: () => 1, cutWait: [1, 1, 1],
  dry: () => Promise.resolve({ rev: 1, warnings: [] }), run: () => { log.runs++; return Promise.reject(NET); },
  applied, onDone: (res, how) => { log.done.push(how); } });
// 1) applied: the fresh list has no key — «applied», no error, the confirmation closed
let l1 = { runs: 0, done: [], asked: 0 };
const c1 = make(() => { l1.asked++; return Promise.resolve(true); }, l1);
c1.open(); await tick(5);
find(c1.el, "Удалить ключ").click(); await tick(0);
out.checking = texts(c1.el);
await tick(30);
out.one = [l1.done, l1.asked, c1.phase(), texts(c1.el).filter((x) => /Нет связи/.test(x)).length];
// 2) not applied — the error of before with «Повторить»
let l2 = { runs: 0, done: [] };
const c2 = make(() => Promise.resolve(false), l2);
c2.open(); await tick(5);
find(c2.el, "Удалить ключ").click(); await tick(30);
out.two = [l2.done, c2.phase(), texts(c2.el).some((x) => /Нет связи/.test(x)), !!find(c2.el, "Повторить")];
// 3) the panel still away at the first look — the next pause, then applied
let l3 = { runs: 0, done: [], asked: 0 };
const c3 = make(() => { l3.asked++; return l3.asked < 2 ? Promise.reject(NET) : Promise.resolve(true); }, l3);
c3.open(); await tick(5);
find(c3.el, "Удалить ключ").click(); await tick(40);
out.three = [l3.done, l3.asked];
// 4) the check itself refused (500) — not applied
let l4 = { runs: 0, done: [] };
const c4 = make(() => Promise.reject({ status: 500, code: 1 }), l4);
c4.open(); await tick(5);
find(c4.el, "Удалить ключ").click(); await tick(30);
out.four = [l4.done, c4.phase()];
// 5) no o.applied — as before: the error at once
let l5 = { runs: 0, done: [] };
const c5 = make(undefined, l5);
c5.open(); await tick(5);
find(c5.el, "Удалить ключ").click(); await tick(5);
out.five = [l5.done, c5.phase(), !!find(c5.el, "Повторить")];
// 6) closed while checking — nothing said after
let l6 = { runs: 0, done: [] };
const c6 = make(() => new Promise((r) => setTimeout(() => r(true), 20)), l6);
c6.open(); await tick(5);
find(c6.el, "Удалить ключ").click(); await tick(2); c6.close(); await tick(40);
out.six = l6.done;
out.waits = Kit.CUT_WAIT_MS;
console.log(JSON.stringify(out));
""")
        self.assertIn("Связь прервалась — проверяю, применилось ли изменение…", out["checking"])
        self.assertEqual(out["one"], [["applied"], 1, "idle", 0])
        self.assertEqual(out["two"], [[], "error", True, True])
        self.assertEqual(out["three"], [["applied"], 2])
        self.assertEqual(out["four"], [[], "error"])
        self.assertEqual(out["five"], [[], "error", True])
        self.assertEqual(out["six"], [])
        self.assertTrue(2000 <= out["waits"][0] <= 3000 and sum(out["waits"]) <= 10000, out["waits"])


class WiredTest(unittest.TestCase):
    """Every write of a key of an exit that may be cut asks the fresh data: delete, the three moves, «Добавить»."""

    def test_the_places(self):
        app, eg, ux = read("app.js"), read("pages/exits-groups.js"), read("ux.js")
        self.assertRegex(app, r"run: \(rev\) => API\.exits\.del\(r\.id, rev\),\s+applied: exitGone\(r\.id\)")
        self.assertEqual(len(re.findall(r"K\.API\.exits\.move\(", eg)), 8)                       # 4 dry + 4 run
        self.assertEqual(len(re.findall(r"\n\s+applied: (?:movedTo\(|\(\) => movedTo\()", eg)), 4)
        self.assertRegex(eg, r"exitEditReq\(id, Object\.assign\(\{\}, bodyOf\(\), \{ rev \}\), false\);\s*\},\s*\n\s+applied: \(\) => K\.load\(\"exits\"\)")
        self.assertEqual(len(re.findall(r'how === "ok" \|\| how === "applied"', eg)), 5)         # 4 moves + editExitDialog
        self.assertIn('if (!r && failed && failed.code === "net") {', app)                     # the dialog «Добавить»
        self.assertIn("if (await keysAdded(key)) {", app)
        self.assertIn('applied: (kind, text) => (kind === "key" ? keysAdded(text) : kind === "sub" ? subAdded(subsBefore, text) : Promise.resolve(false)),', app)
        self.assertIn("e.code === 'net' && typeof o.applied === 'function'", ux)

    def test_the_words(self):
        for lang, check, done in (("ru", "Связь прервалась — проверяю, применилось ли изменение…",
                                   "Изменение применилось: связь прерывалась на перезапуске шлюза, панель снова на связи."),
                                  ("en", "The connection dropped — checking whether the change was applied…",
                                   "The change was applied: the connection dropped while the gateway restarted, the panel is back.")):
            words = read("kit-i18n-%s.js" % lang)
            self.assertIn('"kit.cutCheck": "%s"' % check, words)
            self.assertIn('"kit.appliedCut": "%s"' % done, words)


@unittest.skipUnless(HAS_NODE, "no node")
class KeysInPoolTest(unittest.TestCase):
    def test_the_keys_of_the_text_in_the_pool(self):
        js = read("app.js")
        out = run_node(STUBS % read("i18n-ru.js") + jsparts.function(js, "keysInPool") + r"""
console.log(JSON.stringify([keysInPool({ items: [{ in_pool: true }] }), keysInPool({ items: [{ in_pool: true }, { problem: "x" }] }),
  keysInPool({ items: [{ in_pool: true }, { in_pool: false }] }), keysInPool({ items: [{ problem: "x" }] }),
  keysInPool({ items: [] }), keysInPool({ subscription: true }), keysInPool(null)]));
""")
        self.assertEqual(out, [True, True, False, False, False, False, False])


@unittest.skipUnless(HAS_NODE, "no node")
class ExitsInputCutTest(unittest.TestCase):
    def test_the_form_after_a_cut(self):
        out = ux_node(prelude() + r"""
(async () => {
  const calls = [];
  let applied = true;
  const NET = Object.assign(new Error("Нет связи с панелью. Проверьте туннель или сеть и повторите."), { status: 0, code: "net" });
  const api = { preview: () => Promise.resolve({ items: [{ name: "Vienna", title: "VLESS" }], module_build: false }),
    addKey: () => Promise.reject(NET), addSub: () => Promise.reject(NET) };
  const e = X.exitsInput({ lang: "ru", api, rows: [], onAdded: (k) => calls.push(["added", k]), onError: () => calls.push("error"),
    applied: (kind, text) => { calls.push(["applied", kind, text.slice(0, 8)]); return Promise.resolve(applied); },
    onApplied: (k) => calls.push(["onApplied", k]) });
  document.body.appendChild(e.el);
  const ta = e.el.all((n) => n.tagName === "TEXTAREA")[0];
  const add = btnText(e.el, "Добавить");
  input(ta, "vless://uuid@203.0.113.10:443#Vienna"); await tick();
  add.click(); await flush();
  const r = { yes: calls.slice(), clearedYes: ta.value, errYes: txtOf(byCls(e.el, "ux-ei__state")[0]) };
  calls.length = 0; applied = false;
  input(ta, "vless://uuid@203.0.113.11:443#Riga"); await tick();
  add.click(); await flush();
  r.no = calls.slice(); r.keptNo = ta.value; r.errNo = txtOf(byCls(e.el, "ux-ei__state")[0]);
  console.log(JSON.stringify(r));
})();
""")
        self.assertEqual(out["yes"], [["applied", "key", "vless://"], ["onApplied", "key"]])
        self.assertEqual(out["clearedYes"], "")
        self.assertNotIn("Нет связи", out["errYes"])
        self.assertEqual(out["no"], [["applied", "key", "vless://"], "error"])
        self.assertEqual(out["keptNo"], "vless://uuid@203.0.113.11:443#Riga")
        self.assertIn("Нет связи", out["errNo"])


if __name__ == "__main__":
    unittest.main()
