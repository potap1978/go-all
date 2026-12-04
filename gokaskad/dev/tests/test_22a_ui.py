"""Owner 14.11, the small bugs of 3.3.7.21 (k3/handoff/GOAL-2026-11-14-videos-tutorial.md, «fix the small bugs», wt-22a):

1  the exit node: the wizard promises «Kaskad сам поставит goAmnezia Pro и goVLESS» — the window «Добавить ноду выхода»
   chose goAmnezia Pro alone; both by default, the second product still goes off by one press, and the whole way of
   two products (the answer of the window, the options of the installation, the exits and their levels) holds.
2  the Kaskad server without IPv6 while a node's IPv6 exits are made: said at the window, at the wizard's stage and on
   the panel's page of the nodes — by the addresses and the route of this server, no call outside.
3  the wizard's DNS view «wait» named no leftover record: an A record beside the right one (``partial``) and a foreign
   AAAA wait for ever — the addresses and «измените или удалите», as «не туда» does.
4  the EN tunnel name «goKaskadPro-telefon-awg31»: the product names a file by the device's name (nothing Russian of
   its own) — the word was sewn into the wizard's mock.
5  the mock scenes of «Готово» called their person «Мама» in every language.
"""

import json
import os
import re
import shutil
import subprocess
import unittest
import unittest.mock

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def read(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


def run_node(script, *args):
    res = subprocess.run(["node", "-e", script] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if res.returncode != 0:
        raise AssertionError(res.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


def i18n(rel):
    return dict((k, json.loads('"%s"' % v)) for k, v in re.findall(r'(?m)^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', read(rel)))


# ── 3: the DNS view of the wizard ──────────────────────────────────────────────────────────────────────────────────

class DnsForeignTest(unittest.TestCase):
    OWN4, OWN6 = ["203.0.113.10"], ["2001:db8:10::1"]

    def doc(self, a, aaaa=(), a_status="ok", own4=None, own6=None):
        from kaskad.site import dns as sdns
        return sdns.evaluate(a_status, list(a), list(aaaa), self.OWN4 if own4 is None else own4,
                             self.OWN6 if own6 is None else own6)

    def test_foreign_names_the_leftover_records(self):
        from kaskad.site import dns as sdns
        f = sdns.foreign
        # a record of an old server beside the right one
        self.assertEqual(f(self.doc(["203.0.113.10", "198.51.100.7"])), (["198.51.100.7"], []))
        # every A record right, an AAAA elsewhere (the node's own IPv6 is not foreign)
        self.assertEqual(f(self.doc(["203.0.113.10"], ["2001:db8:10::1", "2001:db8:99::5"])), ([], ["2001:db8:99::5"]))
        self.assertEqual(f(self.doc(["203.0.113.10", "198.51.100.7"], ["2001:db8:99::5"])),
                         (["198.51.100.7"], ["2001:db8:99::5"]))
        # «не туда» and «нет записи» name their A list themselves: only the AAAA part
        self.assertEqual(f(self.doc(["198.51.100.7"], ["2001:db8:99::5"])), ([], ["2001:db8:99::5"]))
        self.assertEqual(f(self.doc([], ["2001:db8:99::5"])), ([], ["2001:db8:99::5"]))
        # all is well; the node cannot tell (no answer, its own addresses unknown); Cloudflare has its own advice
        self.assertEqual(f(self.doc(["203.0.113.10"], ["2001:db8:10::1"])), ([], []))
        self.assertEqual(f(self.doc(["198.51.100.7"], ["2001:db8:99::5"], a_status="fail")), ([], []))
        self.assertEqual(f(self.doc(["203.0.113.10", "198.51.100.7"], ["2001:db8:99::5"], own4=[])), ([], []))
        self.assertEqual(f(self.doc(["203.0.113.10", "104.16.1.1"], ["2606:4700::1"])), ([], []))
        for junk in (None, [], {}, {"state": "partial"}, {"state": "partial", "a": None, "own": None}):
            self.assertEqual(f(junk), ([], []))

    def test_the_page_gets_the_addresses_and_goes_on_checking(self):
        """``dns_doc``: the view stays «wait» (the page polls on: the person fixes the record), with the addresses."""
        from kaskad.setup import steps
        part = steps.dns_doc(self.doc(["203.0.113.10", "198.51.100.7"]))
        self.assertEqual((part["dns"], part["dns_state"], part["ready"]), ("wait", "partial", False))
        self.assertEqual((part["foreign"], part["foreign6"]), (["198.51.100.7"], []))
        six = steps.dns_doc(self.doc(["203.0.113.10"], ["2001:db8:99::5"]))
        self.assertEqual((six["dns"], six["dns_state"], six["ready"]), ("wait", "ok", False))
        self.assertEqual((six["foreign"], six["foreign6"]), ([], ["2001:db8:99::5"]))
        ok = steps.dns_doc(self.doc(["203.0.113.10"]))
        self.assertEqual((ok["dns"], ok["foreign"], ok["foreign6"]), ("ok", [], []))
        wait = steps.dns_doc(self.doc([], a_status="fail"))
        self.assertEqual((wait["dns"], wait["foreign"], wait["foreign6"]), ("wait", [], []))


DNS_STUBS = """
const window = {};
%s
const DICT = window.KASKAD_SETUP_I18N_EN || window.KASKAD_SETUP_I18N || {};
const t = (k, v) => { let s = DICT[k] || k; Object.keys(v || {}).forEach((x) => { s = s.split("{" + x + "}").join(v[x]); }); return s; };
const arr = (x) => (Array.isArray(x) ? x : []);
const S = { res: {} };
const now = () => 5000, mmss = (s) => "t" + s, ip = () => "203.0.113.10";
const domReady = () => true, domName = (x) => x, checkDomain = () => {}, resNote = () => null, icon = (n) => "icon:" + n;
const h = (tag, a, ...kids) => ({ tag, a: a || {}, kids: [].concat(...kids).filter((x) => x !== null && x !== undefined) });
%s
const view = (d, since) => {
  const b = dnsBlock({ dns: d, checked: "k3.example.com", name: "k3.example.com", dnsSince: since || 4990 });
  const texts = [];
  (function w(v) { if (Array.isArray(v)) v.forEach(w); else if (v && typeof v === "object") { if (v.a && typeof v.a.text === "string") texts.push(v.a.text); w(v.kids); } })(b);
  return { tone: b.a["data-tone"], texts, timer: JSON.stringify(b).indexOf("data-since") >= 0 };
};
"""


@unittest.skipUnless(shutil.which("node"), "нет node")
class DnsBlockTest(unittest.TestCase):

    def run_js(self, lang, body):
        js = read("setup/setup.js")
        return run_node(DNS_STUBS % (read("setup/setup-i18n-%s.js" % lang), jsparts.const(js, "nbHy") + "\n" + jsparts.function(js, "dnsBlock")) + body)

    def test_a_leftover_record_is_named_not_waited_for(self):
        body = """
const base = { dns: "wait", ready: false, own: ["203.0.113.10"], hint_after: 900 };
console.log(JSON.stringify({
  partial: view(Object.assign({}, base, { dns_state: "partial", a: ["203.0.113.10", "198.51.100.7"], foreign: ["198.51.100.7"], foreign6: [] })),
  aaaa: view(Object.assign({}, base, { dns_state: "ok", a: ["203.0.113.10"], foreign: [], foreign6: ["2001:db8:99::5"] })),
  both: view(Object.assign({}, base, { dns_state: "partial", a: ["203.0.113.10", "198.51.100.7"], foreign: ["198.51.100.7"], foreign6: ["2001:db8:99::5"] })),
  wrong6: view({ dns: "elsewhere", dns_state: "elsewhere", a: ["198.51.100.7"], own: ["203.0.113.10"], foreign: [], foreign6: ["2001:db8:99::5"] }),
  wait: view(Object.assign({}, base, { dns_state: "unknown", a: [], foreign: [], foreign6: [] })),
  old: view(Object.assign({}, base, { dns_state: "partial", a: ["203.0.113.10", "198.51.100.7"] })),
  late: view(Object.assign({}, base, { dns_state: "unknown", a: [], foreign: [], foreign6: [] }), 1000),
  none6: view({ dns: "none", dns_state: "none", ready: false, a: [], own: ["203.0.113.10"], foreign: [], foreign6: ["2001:db8:99::5"] }),
}));
"""
        for lang, words in (("ru", ("лишняя A\u2011запись", "Удалите запись с 198.51.100.7 — проверим",
                                    "запись AAAA на другой адрес", "удалите её", "Пока не видно.", "измените")),
                            ("en", ("leftover A record", "Delete the record with 198.51.100.7 — we",
                                    "AAAA record to another address", "delete it", "Not visible yet.", "change it"))):
            out = self.run_js(lang, body)
            p, six, both = out["partial"], out["aaaa"], out["both"]
            self.assertEqual((p["tone"], p["timer"]), ("err", False), lang)           # not the spinner with a timer
            self.assertIn(words[0], p["texts"][0])
            self.assertIn(words[1], p["texts"][1])
            # review 22a п. 6: «change it to the server address» made a second A record of the same address — only delete
            self.assertNotIn(words[5], p["texts"][1])
            self.assertNotIn("203.0.113.10", p["texts"][1])
            # review 22a п. 5: no A record yet (none) and a foreign AAAA — «пока не видно» as usual, the AAAA named in it
            n6 = out["none6"]
            self.assertEqual((n6["tone"], n6["timer"], n6["texts"][0]), ("wait", True, words[4]), lang)
            self.assertIn("2001:db8:99::5", n6["texts"][1])
            self.assertIn(words[3], n6["texts"][1])
            self.assertIn(i18n("setup/setup-i18n-%s.js" % lang)["dm.waitS"], n6["texts"][1])
            self.assertIn("k3.example.com", p["texts"][1])
            self.assertEqual((six["tone"], six["timer"]), ("err", False), lang)
            self.assertIn(words[2], six["texts"][0])
            self.assertIn("2001:db8:99::5", six["texts"][1])
            self.assertIn(words[3], six["texts"][1])
            # both leftovers at once: one box, the two records named — not one round of fixing after another
            self.assertIn("198.51.100.7", both["texts"][1])
            self.assertIn("2001:db8:99::5", both["texts"][1])
            self.assertIn("2001:db8:99::5", out["wrong6"]["texts"][1])                # «не туда» with a foreign AAAA
            self.assertIn("198.51.100.7", out["wrong6"]["texts"][1])
            # nothing foreign known (a record just made, an answer of an older server): waiting as before
            for k in ("wait", "old"):
                self.assertEqual((out[k]["tone"], out[k]["timer"], out[k]["texts"][0]), ("wait", True, words[4]), (lang, k))
            self.assertIn(i18n("setup/setup-i18n-%s.js" % lang)["dm.hints"], out["late"]["texts"])   # 15 min: the hints stay
            for v in (p, six, both, out["none6"]):
                self.assertFalse(any("{" in x for x in v["texts"]), v["texts"])        # every «{name}» filled

    def test_texts_in_both_languages(self):
        ru, en = i18n("setup/setup-i18n-ru.js"), i18n("setup/setup-i18n-en.js")
        for k in ("dm.partial", "dm.partialB", "dm.aaaa", "dm.aaaaB"):
            self.assertTrue(ru.get(k) and en.get(k), k)
            self.assertFalse(re.search("[А-Яа-яЁё]", en[k]), k)
            self.assertEqual(sorted(re.findall(r"\{(\w+)\}", ru[k])), sorted(re.findall(r"\{(\w+)\}", en[k])), k)

    def test_a_record_never_breaks_at_the_hyphen(self):
        # stand 3.3.7.22 §8a: at 390 px the title broke as «…лишняя A-» / «запись.»; the wizard writes «A‑запись» with
        # the non-breaking hyphen U+2011 in every text of its dictionary
        ru = i18n("setup/setup-i18n-ru.js")
        plain = sorted(k for k, v in ru.items() if re.search(r"\bA+-запис", v))
        self.assertEqual(plain, [])
        self.assertIn("A‑запись", ru["dm.partial"])
        self.assertGreaterEqual(sum("A‑запис" in v for v in ru.values()), 7)
        # review 3.3.7.22 F4: the texts of the server reach the wizard too — the advice of the DNS check (site.dns.*, the
        # body of «не туда» without addresses) and the text of a step (resNote: «Проверьте, что A-запись…» of
        # site.acme.failed). The catalog keeps the plain hyphen (the terminal reads it too); the page writes U+2011
        with open(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", "ru", "site.json"), encoding="utf-8") as f:
            cat = json.load(f)
        server = sorted(v for k, v in cat.items() if re.search(r"\bA+-запис", v) and k.startswith(("site.dns.", "site.acme.")))
        self.assertGreaterEqual(len(server), 6)
        body = "console.log(JSON.stringify(%s.map((a) => view({ dns: \"elsewhere\", dns_state: \"elsewhere\", a: [], own: [\"203.0.113.10\"], advice: a }).texts)));" % json.dumps(server)
        shown = self.run_js("ru", body)
        js = read("setup/setup.js")
        notes = run_node(jsparts.const(js, "nbHy") + "\nconst arr = (x) => (Array.isArray(x) ? x : []), t = (k) => k, btn = () => null, actionBtns = () => [];\n"
                         "const note = (tone, title, body) => [title, body];\n" + jsparts.function(js, "resNote") +
                         "\nconst xs = %s;\nconsole.log(JSON.stringify(xs.map((x) => [resNote({ state: \"error\", error: { text: x } }), "
                         "resNote({ state: \"checking\", text: x }), resNote({ state: \"partial\", text: x, data: { warnings: [x] } })])));" % json.dumps(server))
        for got in (shown, notes):
            flat = json.dumps(got, ensure_ascii=False)
            self.assertIsNone(re.search(r"\bA+-запис", flat), flat[:300])
            self.assertIsNone(re.search("(?<!A)\u2011запис", flat))                   # only after «A» / «AAAA»
            self.assertGreaterEqual(flat.count("\u2011запис"), len(server))
        self.assertTrue(all(re.search(r"\bA+-запис", v) for v in server))           # the catalog keeps the plain hyphen

    def test_the_mock_shows_both_cases(self):
        """The scenes «лишняя A-запись» and «чужая AAAA» of the mock answer in the shape of the server (``dns_doc``)."""
        script = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/setup/index.html?mock=1&lat=0&pw=1&step=domain");
require(process.argv[1]);
const M = window.KASKAD_SETUP_MOCK;
const post = (p, b) => M.fetch("api/setup/" + p, {method: "POST", headers: {"X-Kaskad-Admin": "1"}, body: JSON.stringify(b)}).then((r) => r.json());
(async () => {
  const out = {};
  for (const k of ["partial", "aaaa", "wait", "elsewhere"]) { M.flags.dns = k; out[k] = (await post("step/dns", { name: "k3.example.com" })).data; }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error("FAIL", e); process.exit(1); });
"""
        out = run_node(script, os.path.join(STATIC, "setup", "dev-mock-setup.js"))
        from kaskad.setup import steps
        from kaskad.site import dns as sdns
        keys = set(steps.dns_doc(sdns.evaluate("ok", ["203.0.113.10"], [], ["203.0.113.10"], [])))
        for k in ("partial", "aaaa", "wait", "elsewhere"):
            self.assertEqual(set(out[k]) - {"kept", "switch"}, keys, k)
        self.assertEqual((out["partial"]["dns"], out["partial"]["dns_state"], len(out["partial"]["foreign"])), ("wait", "partial", 1))
        self.assertEqual((out["aaaa"]["dns"], out["aaaa"]["dns_state"], len(out["aaaa"]["foreign6"])), ("wait", "ok", 1))
        self.assertEqual((out["wait"]["foreign"], out["wait"]["foreign6"]), ([], []))
        view = read("setup/dev-view-setup.js")
        for scene in ('"domain.partial"', '"domain.aaaa"'):
            self.assertIn(scene, view)


# ── 4, 5: the names of the mock ────────────────────────────────────────────────────────────────────────────────────

MOCK_ISSUE = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/setup/index.html?mock=1&lat=0&pw=1&step=done");
globalThis.document = { documentElement: { lang: process.argv[2] } };
require(process.argv[1]);
const M = window.KASKAD_SETUP_MOCK;
const post = (p, b) => M.fetch("api/setup/" + p, {method: "POST", headers: {"X-Kaskad-Admin": "1"}, body: JSON.stringify(b)}).then((r) => r.json());
(async () => {
  const out = [];
  for (const [who, pf, inb] of JSON.parse(process.argv[3])) {
    const p = await post("step/person", { user: who, device: who + " · iPhone", platform: pf, inbound: inb });
    const r = await post("step/issue", { device: p.data.device, inbound: inb, os: pf });
    out.push({ files: r.data.items.map((x) => x.filename).filter(Boolean), all: JSON.stringify(r) });
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error("FAIL", e); process.exit(1); });
"""


class TunnelNameTest(unittest.TestCase):

    def test_the_product_names_a_tunnel_by_the_device(self):
        """The product (``issue_os.conf_filename``) takes the device's own name — the wizard's «{кто} · {платформа}»
        without the platform; a Latin name stays as typed, nothing Russian is added (names issued before are not
        touched: the function is as it was)."""
        from kaskad.gw import issue_os
        f = issue_os.conf_filename
        self.assertEqual(f("awg3", "3.1", device={"id": "d-1", "name": "Mom · iPhone / iPad", "platform": "ios",
                                                  "access": ["awg3"]}), "goKaskadPro-Mom.conf")
        self.assertEqual(f("awg3", "3.1", device={"id": "d-1", "name": "Mom · iPhone / iPad", "platform": "ios",
                                                  "access": ["awg3", "awg2"]}), "goKaskadPro-Mom-awg31.conf")
        self.assertEqual(f("awg3", "3.1", device={"id": "d-1", "name": "Device · iPhone / iPad", "platform": "ios",
                                                  "access": ["awg3"]}), "goKaskadPro-Device.conf")
        # the wizard's own words of a device without a name — in the page's language
        en = i18n("setup/setup-i18n-en.js")
        self.assertEqual((en["d.noName"], en["d.anyDevice"], en["d.whoPh"]), ("Unnamed", "Device", "For example, Mom"))

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_the_mock_names_a_file_by_the_device_too(self):
        mock = os.path.join(STATIC, "setup", "dev-mock-setup.js")
        cases = [["Mom", "ios", "awg3"], ["Mom", "android", "wg"], ["Mom", "ios", "sstp"]]
        en = run_node(MOCK_ISSUE, mock, "en", json.dumps(cases))
        self.assertEqual(en[0]["files"], ["goKaskadPro-Mom-awg31.conf"])
        self.assertEqual(en[1]["files"], ["gKP-Mom-wg.conf"])
        for row in en:
            self.assertNotIn("telefon", row["all"])
            self.assertNotIn("mama", row["all"])
        self.assertIn("mom-ios", en[2]["all"])                               # the login of the mock — by the name too
        ru = run_node(MOCK_ISSUE, mock, "ru", json.dumps([["Мама", "ios", "awg3"],
                                                          ["Бабушка Валя", "android", "awg2"]]))
        self.assertEqual(ru[0]["files"], ["goKaskadPro-mama-awg31.conf"])
        self.assertEqual(ru[1]["files"], ["gKP-babus-awg20.conf"])           # the tunnel name of Android: 15 at most
        self.assertLessEqual(len(ru[1]["files"][0]) - len(".conf"), 15)
        src = read("setup/dev-mock-setup.js")
        self.assertNotIn("telefon", src)
        self.assertNotIn('"mama-"', src)

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_the_scenes_name_their_person_in_the_page_language(self):
        src = read("setup/dev-view-setup.js")
        names = sorted(set(re.findall(r'issue\("[a-z]+", "([^"]+)"', src)))
        self.assertIn("Мама", names)
        script = "\n".join([jsparts.const(src, "WHO_EN"), jsparts.const(src, "whoName"), jsparts.function(src, "issue"), """
const u = {}, ui = () => u, A = () => ({ render() {} }), wait = async () => {};
const run = async (lang, who) => { globalThis.document = { documentElement: { lang }, querySelector: () => null }; await issue("ios", who); return u.who; };
(async () => {
  const out = { en: [], ru: [] };
  for (const who of JSON.parse(process.argv[1])) { out.en.push(await run("en", who)); out.ru.push(await run("ru", who)); }
  out.own = await run("en", "Alex");
  console.log(JSON.stringify(out));
})();
"""])
        out = run_node(script, json.dumps(names))
        self.assertEqual(out["ru"], names)
        for who in out["en"]:                                 # every person of the scenes has an English name
            self.assertFalse(re.search("[А-Яа-яЁё]", who), who)
        self.assertEqual(out["en"][names.index("Мама")], "Mom")
        self.assertEqual(out["own"], "Alex")


# ── 1: both products by default ────────────────────────────────────────────────────────────────────────────────────

# what the window «Добавить ноду выхода» sends by «Поставить» with nothing changed but the terms ticked and «Нет домена»
# pressed (Reality: no domain is asked) — tests/test_nodes_flow.py installs exactly this (the same literal there)
WINDOW_DEFAULT = {"products": ["goamnezia", "govless"], "ga_mode": "lite", "gv_mode": "lite", "domain": None,
                  "families": None, "group": None, "shield": {"scan": True, "vk": True}, "gv_panel_port": None,
                  "gv_sub_port": None, "ga_port": None, "ga_dns": None, "addr4": None, "addr6": None, "accept_terms": True}

WIN_STUBS = """
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
let ROWS = [];
const H = { tn: (k, n) => k + ":" + n, exits: () => ROWS, fmtDur: (s) => s + "s", groups: () => [] };
const U = { chip: (text, tone) => ({ chip: text, tone }), list: (items) => ({ list: items }), p: (x) => ({ p: x }),
  al: (k, a, b, o) => ({ al: [k, a, b], btns: (o && o.btns) || [] }), btn: (l, kind, act) => ({ btn: l, act, setAttribute() {} }),
  radio: (items) => ({ radio: items }), check: (items) => ({ check: items }),
  kv: (x) => ({ kv: x }), field: (l, x) => ({ field: l }), input: () => ({ input: 1 }), select: () => ({ select: 1 }), seg: () => ({ seg: 1 }) };
const el = (tag, a, ...kids) => ({ tag, a, kids });
const lab = (text) => ({ lab: text });
const ringEl = () => "ring";
const N = {};
let DRAWS = 0;
const draw = () => { DRAWS++; };
const change = () => {}, again = () => {}, what = () => {}, cancel = () => {}, domainField = () => ({ domain: 1 }), tune = () => {};
// every button of the body (alerts, toolbars, rows) and the texts of the alerts
const walk = (v, f) => { if (Array.isArray(v)) v.forEach((x) => walk(x, f)); else if (v && typeof v === "object") { f(v); Object.keys(v).forEach((k) => { if (k !== "act") walk(v[k], f); }); } };
const btns = (body) => { const o = []; walk(body, (x) => { if (typeof x.btn === "string") o.push(x); }); return o; };
const als = (body) => body.filter((x) => x && x.al).map((x) => x.al);
const FACTS = { os: "Debian 12", mem_mb: 1968, v4: ["192.0.2.40"], v6: ["2001:db8::40"], products: { goinstaller: null, goamnezia: null, govless: null }, ufw: {} };
const mkW = (facts) => fresh({ st: { step: "what", phase: "what", facts: Object.assign({}, FACTS, facts || {}) }, more: false, err: "", seq: 0 });
const mk = (facts) => { const W = mkW(facts); W.st = { step: "what", phase: "what", facts: Object.assign({}, FACTS, facts || {}) }; return W; };
const s2 = (W) => { const body = []; const foot = step2(W, body); const r = body.find((x) => x && x.radio);
  return { body, foot, go: foot[1], on: r ? r.radio.filter((x) => x.on).map((x) => x.title) : [], domain: body.some((x) => x && x.domain) }; };
"""


def win_parts():
    src = read("pages/nodes.js")
    c = lambda n: jsparts.const(src, n)
    f = lambda n: jsparts.function(src, n)
    return "\n".join([c("FINAL"), c("JOKES"), c("TITLE"), c("CMD"), c("PICKS"), c("PICK_FIRST"), c("freePick"), c("freeProducts"),
                      c("fresh"), c("lastLine"), c("codeOf"), c("refusal"), c("NODE_SETTLE_MS"), c("xState"), f("exitsOf"),
                      c("settled"), c("stillChecking"), f("ringOf"), f("nExits"), c("v6Planned"), f("factsLine"), c("famsOf"),
                      f("summary"), c("pickName"), c("pickOf"), c("takingOf"), f("step2"), f("step3"), f("whatValue")])


@unittest.skipUnless(shutil.which("node"), "нет node")
class NodeDefaultBothTest(unittest.TestCase):

    def test_the_window_chooses_both_products(self):
        """The promise of the wizard («Kaskad сам поставит goAmnezia Pro и goVLESS»): a new window has both chosen, four
        exits on a node with IPv6; goVLESS asks its domain (TLS first) and Reality is one press away — the button is
        not left switched off with the way out hidden under «Настроить»; one product is still one press."""
        out = run_node(WIN_STUBS + win_parts() + """
const W = mk();
const a = s2(W);
const first = { products: W.choice.products.slice(), gv: W.choice.gv_mode, ga: W.choice.ga_mode, on: a.on, go: a.go.btn, off: !!a.go.disabled, domain: a.domain,
  links: btns(a.body).map((x) => x.btn) };
W.choice.accept_terms = true;
const b0 = s2(W);                                            // the terms ticked, no domain yet: still off
btns(b0.body).find((x) => x.btn === "nw.noDomain").act();    // «Нет домена — поставить goVLESS с Reality»
const b = s2(W);
const lite = { gv: W.choice.gv_mode, go: b.go.btn, off: !!b.go.disabled, off0: !!b0.go.disabled, domain: b.domain, links: btns(b.body).map((x) => x.btn), value: whatValue(W.choice) };
btns(b.body).find((x) => x.btn === "nw.haveDomain").act();   // back to TLS with a domain
const back = { gv: W.choice.gv_mode, domain: s2(W).domain };
W.choice.domain = "vpn.example.com";
const pro = { off: !!s2(W).go.disabled, value: whatValue(W.choice) };
// one product: the radio of goAmnezia Pro — no domain, two exits
const r = s2(W).body.find((x) => x && x.radio).radio;
r[0].pick();
const one = { products: W.choice.products.slice(), go: s2(W).go.btn, off: !!s2(W).go.disabled, domain: s2(W).domain };
console.log(JSON.stringify({ first, lite, back, pro, one, draws: DRAWS }));
""")
        first, lite = out["first"], out["lite"]
        self.assertEqual(first["products"], ["goamnezia", "govless"])
        self.assertEqual((first["ga"], first["gv"]), ("lite", "pro"))          # goVLESS: TLS with a domain first
        self.assertEqual(first["on"], ['nw.pBoth'])
        self.assertEqual(first["go"], "nw.go:4")
        self.assertTrue(first["off"] and first["domain"])
        self.assertIn("nw.noDomain", first["links"])
        self.assertEqual((lite["gv"], lite["domain"], lite["off0"], lite["off"], lite["go"]), ("lite", False, True, False, "nw.go:4"))
        self.assertIn("nw.haveDomain", lite["links"])
        self.assertNotIn("nw.noDomain", lite["links"])
        self.assertEqual(lite["value"], WINDOW_DEFAULT)
        self.assertEqual(out["back"], {"gv": "pro", "domain": True})
        self.assertFalse(out["pro"]["off"])
        self.assertEqual(out["pro"]["value"], dict(WINDOW_DEFAULT, gv_mode="pro", domain="vpn.example.com"))
        self.assertEqual(out["one"], {"products": ["goamnezia"], "go": "nw.go:2", "off": False, "domain": False})

    def test_a_product_already_there_is_not_chosen_again(self):
        """The default of a node that has a product: «Взять выходы» when they can be taken; when not — the product that
        is not there (never the one standing, never «both»); both stand — nothing to install."""
        out = run_node(WIN_STUBS + win_parts() + """
const no = { code: "E_X", text: "нельзя" };
const pick = (have, takeNo) => { const W = mk({ products: Object.assign({ goinstaller: "1.3.2", goamnezia: null, govless: null }, have), take_no: takeNo ? no : null });
  const r = s2(W); return { take: W.choice.take, products: W.choice.products.slice(), off: !!r.go.disabled }; };
console.log(JSON.stringify({ takeGa: pick({ goamnezia: "1.0.14" }), gaNo: pick({ goamnezia: "1.0.14" }, true), gvNo: pick({ govless: "1.5.0" }, true),
  bothNo: pick({ goamnezia: "1.0.14", govless: "1.5.0" }, true), free: [freeProducts({}), freeProducts(null), freeProducts({ goamnezia: "1" }), freeProducts({ govless: "1" }), freeProducts({ goamnezia: "1", govless: "1" })] }));
""")
        self.assertEqual(out["takeGa"]["take"], True)
        self.assertEqual(out["takeGa"]["products"], ["goamnezia"])
        self.assertEqual((out["gaNo"]["take"], out["gaNo"]["products"]), (False, ["govless"]))
        self.assertEqual((out["gvNo"]["take"], out["gvNo"]["products"]), (False, ["goamnezia"]))
        self.assertEqual((out["bothNo"]["products"], out["bothNo"]["off"]), ([], True))
        self.assertEqual(out["free"], [["goamnezia", "govless"], ["goamnezia", "govless"], ["govless"], ["goamnezia"], []])

    def test_texts_say_both(self):
        ru, en = i18n("pages/nodes-i18n-ru.js"), i18n("pages/nodes-i18n-en.js")
        for k in ("nw.noDomain", "nw.gvLiteNow", "nw.haveDomain", "nw.k6T", "nw.k6B", "nw.k6Only4", "nw.k6After"):
            self.assertTrue(ru.get(k) and en.get(k), k)
            self.assertFalse(re.search("[А-Яа-яЁё]", en[k]), k)
        pru, pen = i18n("i18n-ru.js"), i18n("i18n-en.js")
        sru, sen = i18n("setup/setup-i18n-ru.js"), i18n("setup/setup-i18n-en.js")
        for text in (pru["nd.lead"], sru["ex.nodeS"], pru["ex.emptyTextNd"]):
            self.assertIn("goAmnezia Pro и goVLESS", text)
        for text in (pen["nd.lead"], sen["ex.nodeS"], pen["ex.emptyTextNd"]):
            self.assertIn("goAmnezia Pro and goVLESS", text)


class NodeDefaultServerTest(unittest.TestCase):
    """The way of the window's default answer on the server: the options of the installation, the users of both products
    on both families, the memory rule, the levels."""

    FACTS = {"v4": ["192.0.2.40"], "v6": ["2001:db8::40"], "products": {"goinstaller": None, "goamnezia": None, "govless": None}}
    INFO = {"listen": [], "reserved": [], "products": {}, "ufw": {"active": False, "limit22": False}}

    def opts(self, **kw):
        from kaskad.gw.nodes import web
        return web.what_opts(dict(WINDOW_DEFAULT, **kw), self.FACTS)

    def test_the_default_answer_is_two_products_on_two_families(self):
        from kaskad.gw.nodes import flow
        o = self.opts()
        self.assertEqual((o["products"], o["ga_mode"], o["gv_mode"], o["domain"], o["families"]),
                         (["goamnezia", "govless"], "lite", "lite", None, [4, 6]))
        with unittest.mock.patch.object(flow, "busy_ports", lambda info: {}), \
                unittest.mock.patch.object(flow, "default_ref", lambda: "test"):
            prods = flow.wanted_products(o, self.INFO, "7f3a9c21d4e85b60", o["families"])
        self.assertEqual([p["id"] for p in prods], ["goamnezia", "govless"])
        self.assertEqual([(p["mode"], p["domain"]) for p in prods], [("lite", None), ("lite", None)])
        self.assertEqual(prods[1]["sni"], "auto")                               # Reality: its site — the product's choice
        names = [u["name"] for p in prods for u in p["users"]]
        # owner 17.11: goAmnezia Pro of a new node — AmneziaWG 3.1 (awg3), one profile
        self.assertEqual([p["profiles"] for p in prods if p["id"] == "goamnezia"],
                         [[{"profile": "awg3", "line": "3.1", "port": 443, "preset": "default"}]])
        self.assertEqual(names, ["k-7f3a9c21-awg3-v4", "k-7f3a9c21-awg3-v6", "k-7f3a9c21-vless-v4", "k-7f3a9c21-vless-v6"])
        # TLS with the node's own domain: the same four, goVLESS «pro» with the domain, goAmnezia Pro stays Lite
        o = self.opts(gv_mode="pro", domain="vpn.example.com")
        self.assertEqual((o["ga_mode"], o["gv_mode"], o["domain"]), ("lite", "pro", "vpn.example.com"))
        # goVLESS never gets its mode by silence, both never with a site of goAmnezia Pro (one TCP 443)
        from kaskad.errors import KaskadError
        for bad in ({"gv_mode": None}, {"ga_mode": "pro", "domain": "vpn.example.com"}, {"gv_mode": "pro"}):
            with self.assertRaises(KaskadError, msg=bad):
                self.opts(**bad)

    def test_two_products_fit_the_2gb_rule(self):
        """«2 ГБ» of a hoster is ~1.9 GiB (1968 MiB): the memory rule is one number for the node — 1800 MiB in Kaskad
        (flow.MEM_MIN) as in goInstaller (IK_MIN_MEM) — not a sum per product: both products pass on it."""
        from kaskad.gw.nodes import flow
        self.assertEqual(flow.MEM_MIN, 1800)
        info = {"time": 1000, "node": {"os": "debian-12", "arch": "amd64", "mem_mb": 1968, "disk_free_mb": 18000}}
        flow.check_facts(info, 1000)                                            # no product in the rule at all
        with self.assertRaises(flow.NodeError) as cm:
            flow.check_facts(dict(info, node=dict(info["node"], mem_mb=1799)), 1000)
        self.assertEqual(cm.exception.ncode, "E_MEM_LOW")
        import inspect
        self.assertNotIn("products", inspect.getsource(flow.check_facts))

    def test_the_exits_of_both_products_go_ipv6_first(self):
        """«IPv6, затем IPv4» (the layout of a clean install): the IPv6 exits of both products — the first level, the
        IPv4 ones — the second (the fallback)."""
        from kaskad.gw import layouts
        self.assertEqual((layouts.CLEAN_INSTALL, layouts.RECOMMENDED), ("v6-first", "v6-first"))
        names = ["k-7f3a9c21-awg2-v4", "k-7f3a9c21-awg2-v6", "k-7f3a9c21-vless-v4", "k-7f3a9c21-vless-v6"]
        ids = ["e-%010x" % i for i in range(1, 5)]
        facts = {"exits": {}, "nodes": ["n-00000001"], "labels": {"n-00000001": "192.0.2.40"}}
        for eid, name in zip(ids, names):
            m = layouts._NODE_EXIT.match(name)
            self.assertTrue(m, name)                                            # both products' names are known
            facts["exits"][eid] = {"node": "n-00000001", "cls": layouts._NODE_CLS[m.group(1)], "fam": "v6" if m.group(2) == "6" else "v4"}
        grp = {"id": "main", "name": "main", "tiers": [{"id": "t-1", "exits": list(ids), "method": "best_rtt"}], "layout": None}
        got = layouts.arrange(grp, layouts.builtin("v6-first"), ids, facts, "ru")
        self.assertEqual([t["exits"] for t in got["tiers"]], [[ids[1], ids[3]], [ids[0], ids[2]]])
        self.assertEqual(got["out"], [])


class NodeDefaultCliTest(unittest.TestCase):

    def parse(self, *argv):
        import argparse
        from kaskad.gw import cli_nodes
        p = argparse.ArgumentParser()
        cli_nodes.register(p.add_subparsers(dest="cmd"))
        return p.parse_args(["exit-node", "add"] + list(argv))

    def test_enter_takes_both_in_a_terminal(self):
        from kaskad.gw import cli_nodes
        from kaskad.i18n import tr
        asked = []

        class Ui(object):
            def choose(self, question, options, default=1, flag=None):
                asked.append((question, len(options), default, flag))
                return default

            def ask(self, question, flag=None):
                raise AssertionError(question)

        with unittest.mock.patch.object(cli_nodes, "_tty", lambda: True):
            o = cli_nodes._opts(self.parse("192.0.2.10", "--domain", "vpn.example.com", "--auth", "password"), Ui())
        self.assertEqual(asked[0], (tr("gw_nodes.ui.product_q"), 3, 3, "--product"))
        self.assertEqual((o["products"], o["ga_mode"], o["gv_mode"], o["domain"]),
                         (["goamnezia", "govless"], None, "pro", "vpn.example.com"))
        # without a terminal nothing is asked and nothing new is needed: goAmnezia Pro, as before
        with unittest.mock.patch.object(cli_nodes, "_tty", lambda: False):
            o = cli_nodes._opts(self.parse("192.0.2.10", "--auth", "password"), Ui())
        self.assertEqual(o["products"], ["goamnezia"])


# ── 2: the Kaskad server without IPv6 ──────────────────────────────────────────────────────────────────────────────

class KaskadV6Test(unittest.TestCase):
    ROUTE = "2606:4700:4700::1111 from :: via fe80::1 dev eth0 proto ra src %s metric 100 pref medium\n"

    def runner(self, answer):
        from kaskad import sysrun
        r = sysrun.FakeRunner()
        r.on(["ip", "-6", "route", "get"], answer)
        return r

    def test_the_kernel_is_asked_and_nobody_else(self):
        from kaskad.gw import addresses
        doc6 = lambda ip: str(ip).startswith("2001:db8:")              # the documentation range stands for a global one
        with unittest.mock.patch.object(addresses, "is_public6", doc6):
            r = self.runner(self.ROUTE % "2001:db8:5::7")
            self.assertIs(addresses.out6_now(r), True)
            self.assertEqual([c[0] for c in r.calls], [["ip", "-6", "route", "get", addresses.PROBE_DST6]])   # one lookup
            self.assertEqual(r.unmatched, [])
            for out in (self.ROUTE % "fd12:3456:789a::1",                # a ULA: no global address of its own
                        self.ROUTE % "fe80::5054:ff:fe12:3456",          # link-local only
                        "2606:4700:4700::1111 from :: dev eth0 metric 100\n",   # no source at all
                        "unreachable 2606:4700:4700::1111 from :: metric 1024\n"):
                self.assertIs(addresses.out6_now(self.runner(out)), False, out)
            for rc, err in ((2, "RTNETLINK answers: Network is unreachable"), (1, "ip: an inet6 address is expected"),
                            (255, "IPv6 is disabled")):
                self.assertIs(addresses.out6_now(self.runner((rc, "", err))), False, err)
            for rc in (127, 124):                                        # no ``ip``, a timeout: nothing is said
                self.assertIsNone(addresses.out6_now(self.runner((rc, "", "x"))))
        # the real rule of a global address: the documentation range is not one
        self.assertIs(addresses.out6_now(self.runner(self.ROUTE % "2001:db8:5::7")), False)
        self.assertIs(addresses.out6_now(self.runner(self.ROUTE % addresses.PROBE_DST6)), True)   # a global one

    def test_the_answer_is_kept_for_the_poll_and_never_raises(self):
        from kaskad.gw import addresses
        from kaskad.gw.nodes import web
        seen = []

        def out6(runner):
            seen.append(runner)
            return [False, True][len(seen) - 1] if len(seen) < 3 else "junk"
        clock = [100.0]
        with unittest.mock.patch.object(addresses, "out6_now", out6), unittest.mock.patch.object(web, "_mono", lambda: clock[0]), \
                unittest.mock.patch.dict(web._K6, {"at": None, "v": None}):
            self.assertIs(web.kaskad_v6("r", ttl=web.K6_TTL), False)
            clock[0] += web.K6_TTL - 1
            self.assertIs(web.kaskad_v6("r", ttl=web.K6_TTL), False)      # the same answer: not asked again
            self.assertEqual(len(seen), 1)
            clock[0] += 2
            self.assertIs(web.kaskad_v6("r", ttl=web.K6_TTL), True)       # older than the TTL: asked
            self.assertIsNone(web.kaskad_v6("r"))                         # no TTL: asked; not a bool — nothing said
            with unittest.mock.patch.object(addresses, "out6_now", mock_raise):
                self.assertIsNone(web.kaskad_v6("r"))

    def test_the_window_gets_the_fact(self):
        from kaskad.gw.nodes import web
        info = {"addrs": [{"family": 4, "addr": "192.0.2.40"}, {"family": 6, "addr": "2001:db8::40"}],
                "node": {"os": "debian-12", "arch": "amd64", "mem_mb": 1968, "disk_free_mb": 18000},
                "products": {}, "ufw": {"active": False, "limit22": False}}
        got = {}

        class S(object):
            cv = unittest.mock.MagicMock()

            def save(self, **kw):
                got.update(kw)

            def ask(self, step, **kw):
                got["asked"] = kw["facts"]
                return {"products": ["goamnezia"]}
        with unittest.mock.patch.object(web, "kaskad_v6", lambda *a, **k: False), \
                unittest.mock.patch.object(web.flow, "take_why", lambda info, prods: None):
            opts = {}
            self.assertTrue(web.WebUi(S()).what(opts, info))
        self.assertIs(got["facts"]["kaskad_v6"], False)
        self.assertIs(got["asked"]["kaskad_v6"], False)
        self.assertEqual(opts, {"products": ["goamnezia"]})
        self.assertNotIn("kaskad_v6", web.facts_of.__code__.co_names)       # the probe's own facts stay the node's

    def test_the_list_says_it_only_when_a_node_has_ipv6_exits(self):
        from kaskad.gw.nodes import store, web
        from kaskad.panel import nodes as pnodes
        asked = []

        def k6(runner=None, ttl=0):
            asked.append(ttl)
            return False
        node = lambda fams: {"id": "n-00000001", "host": "192.0.2.40", "port": 22, "state": "ready",
                             "exits": [{"name": "k-1-awg2-v%d" % f, "id": "e-%010x" % f, "family": f, "kind": "awg"} for f in fams]}

        def listed(nodes):
            with unittest.mock.patch.object(store, "exists", lambda: True), unittest.mock.patch.object(store, "load", lambda: {"nodes": nodes}), \
                    unittest.mock.patch.object(store, "purged", lambda: []), unittest.mock.patch.object(pnodes, "_row", lambda n, snap, run: {"id": n["id"]}), \
                    unittest.mock.patch.object(pnodes.flow, "health_snapshot", lambda: None), unittest.mock.patch.object(pnodes, "_add_view", lambda: None), \
                    unittest.mock.patch.object(pnodes.api, "runner", lambda: "runner"), unittest.mock.patch.object(web, "kaskad_v6", k6):
                return json.loads(pnodes.nodes_list(None).body.decode("utf-8"))
        self.assertIs(listed([node([4, 6])])["kaskad_v6"], False)
        self.assertEqual(asked, [web.K6_TTL])                                # polled: the answer of the last seconds
        self.assertIsNone(listed([node([4])])["kaskad_v6"])                  # no IPv6 exit: the kernel is not asked
        self.assertIsNone(listed([])["kaskad_v6"])
        self.assertEqual(len(asked), 1)

    def test_the_cli_says_it_before_the_installation(self):
        from kaskad.gw.nodes import flow
        from kaskad.i18n import tr
        said = []

        class Ui(object):
            def say(self, line):
                said.append(line)

        class Hooks(object):
            v = False

            def kaskad_v6(self):
                if self.v == "boom":
                    raise RuntimeError("x")
                return self.v
        h = Hooks()
        with unittest.mock.patch.object(flow, "HOOKS", h):
            flow._say_no_v6(Ui(), {"by": "cli"}, [4, 6])
            self.assertEqual(said, [tr("gw_nodes.ui.kaskad_no_v6")])
            flow._say_no_v6(Ui(), {"by": "cli"}, [4])                     # no IPv6 exit is made
            flow._say_no_v6(Ui(), {"by": "panel"}, [4, 6])                # the window says it itself
            for v in (True, None, "boom"):
                h.v = v
                flow._say_no_v6(Ui(), {"by": "cli"}, [4, 6])
            self.assertEqual(len(said), 1)
        # the hook of the service asks the kernel through its runner; the tests' hooks have none — nothing is asked
        self.assertIn("out6_now", flow.Hooks.kaskad_v6.__code__.co_names)
        for lang in ("ru", "en"):
            text = tr("gw_nodes.ui.kaskad_no_v6", lang)
            self.assertNotIn("--family", text)                    # review 22a п. 3: the SSH menu cannot give a flag
            self.assertIn("IPv6", text)
        self.assertFalse(re.search("[А-Яа-яЁё]", tr("gw_nodes.ui.kaskad_no_v6", "en")))


def mock_raise(runner):
    raise OSError("no ip")


@unittest.skipUnless(shutil.which("node"), "нет node")
class KaskadV6UiTest(unittest.TestCase):

    def test_the_window_warns_before_the_installation(self):
        out = run_node(WIN_STUBS + win_parts() + """
const warn = (W) => { const r = s2(W); const a = als(r.body).find((x) => x[1] === "nw.k6T"); return { warn: a ? a[2] : null, go: r.go.btn,
  btn: btns(r.body.filter((x) => x && x.al && x.al[1] === "nw.k6T")).map((x) => x.btn) }; };
const W = mk({ kaskad_v6: false });
const before = warn(W);
btns(s2(W).body).find((x) => x.btn === "nw.k6Only4").act();                 // «Только IPv4»
const after = Object.assign(warn(W), { fams: W.choice.families });
const none6 = mk({ kaskad_v6: false }); none6.choice.addr6 = "none";
const take = mk({ kaskad_v6: false, products: { goinstaller: "1.3.2", goamnezia: "1.0.14", govless: null } });
const only6 = mk({ kaskad_v6: false, v4: [] });
console.log(JSON.stringify({ before, after, yes: warn(mk({ kaskad_v6: true })), unknown: warn(mk({ kaskad_v6: null })), old: warn(mk()),
  node4: warn(mk({ kaskad_v6: false, v6: [] })), none6: warn(none6), take: Object.assign(warn(take), { taking: take.choice.take }), only6: warn(only6) }));
""")
        self.assertEqual(out["before"], {"warn": "nw.k6B", "go": "nw.go:4", "btn": ["nw.k6Only4"]})
        self.assertEqual(out["after"], {"warn": None, "go": "nw.go:2", "btn": [], "fams": [4]})
        for k in ("yes", "unknown", "old", "node4", "none6"):                # IPv6 is there, not asked, an older server,
            self.assertIsNone(out[k]["warn"], k)                             # a node without IPv6, «без IPv6» chosen
        self.assertEqual((out["take"]["warn"], out["take"]["taking"]), ("nw.k6B", True))   # «Взять выходы» makes them too
        self.assertEqual((out["only6"]["warn"], out["only6"]["btn"]), ("nw.k6B", []))      # no IPv4 to fall back to

    def test_the_window_says_why_the_exits_are_silent(self):
        out = run_node(WIN_STUBS + win_parts() + """
const node = (fams) => ({ id: "n-1", step: "done", exits: fams.map((f, i) => ({ id: "e" + i, name: "k-1-awg2-v" + f, family: f })), products: [], access: "" });
const W = (k6no, fams) => ({ st: { step: "started", node: "n-1", facts: {} }, node: node(fams), k6no, choice: { take: false, products: ["goamnezia"], families: fams }, at: Date.now(), d: { close() {} }, err: "" });
const s3 = (w) => { const body = []; step3(w, body); return als(body).filter((x) => x[1] === "nw.k6T").map((x) => x[2]); };
console.log(JSON.stringify({ six: s3(W(true, [4, 6])), four: s3(W(true, [4])), fine: s3(W(false, [4, 6])) }));
""")
        self.assertEqual(out, {"six": ["nw.k6After"], "four": [], "fine": []})
        src = read("pages/nodes.js")
        self.assertIn("W.k6no = d.kaskad_v6 === false;", jsparts.function(src, "pollNode"))

    def test_the_panel_and_the_wizard_show_the_flag_of_the_list(self):
        app = read("app.js")
        out = run_node("\n".join(["const arr = (v) => (Array.isArray(v) ? v : []);", "const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);",
                                  "const num = (v) => (typeof v === 'number' && isFinite(v) ? v : null);", jsparts.const(app, "ndTagsOf"), jsparts.function(app, "normNodes"), """
const n = { id: "n-00000001", host: "192.0.2.40", exits: [{ id: "e1", name: "k-1-awg2-v6", family: 6 }] };
console.log(JSON.stringify([normNodes({ nodes: [n], kaskad_v6: false }).v6no, normNodes({ nodes: [n], kaskad_v6: true }).v6no, normNodes({ nodes: [n], kaskad_v6: null }).v6no,
  normNodes({ nodes: [n] }).v6no, normNodes(null).v6no]));
"""]))
        self.assertEqual(out, [True, False, False, False, False])
        block = jsparts.function(app, "nodesBlock")
        self.assertIn('v.d && v.d.v6no ? U.al("warning", t("nd.k6T"), t("nd.k6B")', block)
        self.assertIn("[going, k6, list]", block)
        groups = read("pages/exits-groups.js")
        self.assertIn("R.data.v6no", jsparts.const(groups, "k6No"))
        build = jsparts.function(groups, "build")
        self.assertIn("k6: k6No()", build)                                   # the block is drawn again when the list comes
        self.assertIn('if (v.k6) out.push(U.al("warning", t("ep.k6T"), t("ep.k6B")', build)
        wizard = jsparts.function(read("setup/setup.js"), "nodeCard")
        self.assertIn('S.res.nodes.kaskad_v6 === false) kids.push(note("warning", t("ex.k6T"), t("ex.k6B")))', wizard)
        for rel, keys in (("i18n-%s.js", ("nd.k6T", "nd.k6B")), ("pages/exits-groups-i18n-%s.js", ("ep.k6T", "ep.k6B")),
                          ("setup/setup-i18n-%s.js", ("ex.k6T", "ex.k6B"))):
            ru, en = i18n(rel % "ru"), i18n(rel % "en")
            for k in keys:
                self.assertTrue(ru.get(k) and en.get(k), k)
                self.assertFalse(re.search("[А-Яа-яЁё]", en[k]), k)
            self.assertIn("хостера", ru[keys[1]])                            # what to do: IPv6 at the hoster, or IPv4 stays
            self.assertIn("IPv4", ru[keys[1]])
            self.assertIn("hoster", en[keys[1]])

    def test_the_mock_has_the_scene(self):
        script = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/index.html?mock=1&nodes=" + process.argv[2]);
globalThis.document = { documentElement: { lang: "ru" } };
globalThis.localStorage = { getItem() { return null; }, setItem() {} };
window.KASKAD_MOCK = { fetch: () => Promise.resolve(new Response("{}", { status: 404 })) };
require(process.argv[1]);
window.KASKAD_MOCK.fetch("api/gw/nodes", {}).then((r) => r.json()).then((d) => console.log(JSON.stringify({ k6: d.kaskad_v6, six: d.nodes.some((n) => n.exits.some((e) => e.family === 6)) })));
"""
        mock_js = os.path.join(STATIC, "dev-mock-nodes.js")
        self.assertEqual(run_node(script, mock_js, "nov6"), {"k6": False, "six": True})
        self.assertEqual(run_node(script, mock_js, "1"), {"k6": True, "six": True})
        self.assertEqual(run_node(script, mock_js, ""), {"k6": None, "six": False})
        for scene in ('"exits.nodenov6"', '"exits.nodewhatnov6"'):
            self.assertIn(scene, read("setup/dev-view-setup.js"))


# ── review 22a (verdict «можно», items 1–4, 7) ─────────────────────────────────────────────────────────────────────

class ReviewCliTest(unittest.TestCase):
    """п. 1: Enter-only in a terminal (both → TLS → empty domain) left domain=None with goVLESS «pro» — a refusal only
    after SSH (E_KEY_COMBINATION). п. 3: Kaskad without IPv6 — the SSH menu asks «IPv4 и IPv6 / Только IPv4»."""

    def parse(self, *argv):
        import argparse
        from kaskad.gw import cli_nodes
        p = argparse.ArgumentParser()
        cli_nodes.register(p.add_subparsers(dest="cmd"))
        return p.parse_args(["exit-node", "add"] + list(argv))

    def ui(self, picks=(), domains=()):
        asked, picks, domains = [], list(picks), list(domains)

        class Ui(object):
            def choose(self, question, options, default=1, flag=None):
                asked.append(("choose", question, list(options), default, flag))
                return picks.pop(0) if picks and question == picks_q[0] else default

            def ask(self, question, flag=None):
                asked.append(("ask", question, flag))
                return domains.pop(0) if domains else ""
        from kaskad.i18n import tr
        picks_q = [tr("gw_nodes.ui.no_domain_q")]
        return Ui(), asked

    def opts(self, ui, *argv):
        from kaskad.gw import cli_nodes
        with unittest.mock.patch.object(cli_nodes, "_tty", lambda: True):
            return cli_nodes._opts(self.parse("192.0.2.10", "--auth", "password", *argv), ui)

    def test_enter_only_never_leaves_tls_without_a_domain(self):
        from kaskad.errors import KaskadError
        from kaskad.i18n import tr
        ui, asked = self.ui()
        with self.assertRaises(KaskadError) as e:                           # Enter to every question: stopped before SSH
            self.opts(ui)
        self.assertEqual(str(e.exception), tr("gw_nodes.err.gv_domain"))
        q = [x for x in asked if x[0] == "choose" and x[1] == tr("gw_nodes.ui.no_domain_q")]
        self.assertEqual(q[0][2:], ([tr("gw_nodes.ui.no_domain_enter"), tr("gw_nodes.ui.no_domain_gv")], 1, "--domain"))
        self.assertEqual(len([x for x in asked if x[0] == "ask"]), 3)
        # «2) Поставить goVLESS с Reality»: both products, Reality, no domain
        ui, asked = self.ui(picks=[2])
        o = self.opts(ui)
        self.assertEqual((o["products"], o["ga_mode"], o["gv_mode"], o["domain"]), (["goamnezia", "govless"], None, "lite", None))
        # «1) Ввести домен» — and the domain this time
        ui, asked = self.ui(picks=[1], domains=["", "vpn.example.com"])
        o = self.opts(ui)
        self.assertEqual((o["gv_mode"], o["domain"]), ("pro", "vpn.example.com"))
        # goAmnezia Pro alone in a mode with a site: its own way without a domain — Lite
        ui, asked = self.ui(picks=[2])
        o = self.opts(ui, "--product", "goamnezia", "--ga-mode", "pro")
        self.assertEqual((o["products"], o["ga_mode"], o["domain"]), (["goamnezia"], "lite", None))
        self.assertIn(tr("gw_nodes.ui.no_domain_ga"), [y for x in asked if x[0] == "choose" for y in x[2]])
        ui, asked = self.ui()
        with self.assertRaises(KaskadError) as e:
            self.opts(ui, "--product", "goamnezia", "--ga-mode", "lite_site")
        self.assertEqual(str(e.exception), tr("gw_nodes.err.ga_domain"))
        # a domain given: nothing of this is asked
        ui, asked = self.ui()
        o = self.opts(ui, "--domain", "vpn.example.com")
        self.assertFalse([x for x in asked if x[0] == "ask" or x[1] == tr("gw_nodes.ui.no_domain_q")])
        for k in ("no_domain_q", "no_domain_enter", "no_domain_gv", "no_domain_ga", "no_domain_both", "kaskad_no_v6_q",
                  "fam_46", "fam_4"):
            self.assertTrue(tr("gw_nodes.ui." + k, "ru") and tr("gw_nodes.ui." + k, "en"), k)
            self.assertFalse(re.search("[А-Яа-яЁё]", tr("gw_nodes.ui." + k, "en")), k)
        self.assertIn("Reality", tr("gw_nodes.ui.no_domain_gv", "ru"))
        self.assertIn("заблокировать", tr("gw_nodes.ui.gv_lite", "ru"))      # п. 7, the CLI's twin of nw.gvLiteNow
        self.assertIn("block", tr("gw_nodes.ui.gv_lite", "en"))

    def test_the_families_are_asked_only_when_nobody_said_them(self):
        from kaskad.gw import cli_nodes
        from kaskad.gw.nodes import flow
        from kaskad.i18n import tr
        ui, _ = self.ui()
        self.assertTrue(self.opts(ui, "--domain", "vpn.example.com")["ask_family"])
        self.assertFalse(self.opts(ui, "--domain", "vpn.example.com", "--family", "46")["ask_family"])
        with unittest.mock.patch.object(cli_nodes, "_tty", lambda: False):
            o = cli_nodes._opts(self.parse("192.0.2.10", "--auth", "password"), ui)
        self.assertFalse(o["ask_family"])
        said, asked = [], []

        class Ui(object):
            pick = 1

            def say(self, line):
                said.append(line)

            def choose(self, question, options, default=1, flag=None):
                asked.append((question, list(options), default, flag))
                return self.pick

        class Hooks(object):
            v = False

            def kaskad_v6(self):
                return self.v
        u, h = Ui(), Hooks()
        with unittest.mock.patch.object(flow, "HOOKS", h):
            self.assertEqual(flow._say_no_v6(u, {"by": "cli", "ask_family": True}, [4, 6]), [4, 6])
            self.assertEqual(asked, [(tr("gw_nodes.ui.kaskad_no_v6_q"), [tr("gw_nodes.ui.fam_46"), tr("gw_nodes.ui.fam_4")],
                                      1, "--family")])
            u.pick = 2
            self.assertEqual(flow._say_no_v6(u, {"by": "cli", "ask_family": True}, [4, 6]), [4])
            self.assertEqual(flow._say_no_v6(u, {"by": "cli"}, [4, 6]), [4, 6])                   # --family / no terminal
            self.assertEqual(flow._say_no_v6(u, {"by": "cli", "ask_family": True}, [6]), [6])     # no IPv4 to fall to
            h.v = True
            self.assertEqual(flow._say_no_v6(u, {"by": "cli", "ask_family": True}, [4, 6]), [4, 6])
            self.assertEqual(len(asked), 2)
            self.assertEqual(said, [tr("gw_nodes.ui.kaskad_no_v6")] * 4)
        # the answer makes the exits: asked before wanted_products (users_of by the families), in add and in «take»
        import inspect
        for fn, after in ((flow.add, "wanted_products("), (flow._take, "manage.take(")):
            src = inspect.getsource(fn)
            self.assertIn("fams = _say_no_v6(ui, opts, [", src)
            self.assertLess(src.index("_say_no_v6("), src.index(after))
            self.assertEqual(src.count("_say_no_v6("), 1)


@unittest.skipUnless(shutil.which("node"), "нет node")
class ReviewUiTest(unittest.TestCase):

    def test_the_phone_keys_part_warns_too(self):
        """п. 2: the phone view of «Ключи и подписки» never said «У сервера Kaskad нет IPv6» (the computer does)."""
        mlist = jsparts.function(read("app.js"), "exitsMlist")
        self.assertIn('nodes: part === "keys" ? nodesData() : null', mlist)           # the block is drawn again by it
        i = mlist.index('if (part === "keys") {')
        self.assertIn('if (v.nodes && v.nodes.v6no) out.push(U.al("warning", t("nd.k6T"), t("nd.k6B"), { role: "status" }));',
                      mlist[i:i + 400])

    def test_the_mock_node_has_the_exits_it_was_asked_for(self):
        """п. 4: «Поставить 4 выхода» of the mock ended with two exits on IPv4 — products × families now, so the scene
        nov6 shows the warning of step 3 (its IPv6 exits)."""
        script = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/index.html?mock=1&nodes=nov6");
globalThis.document = { documentElement: { lang: "ru" } };
globalThis.localStorage = { getItem() { return null; }, setItem() {} };
window.KASKAD_MOCK = { fetch: () => Promise.resolve(new Response("{}", { status: 404 })) };
let T = 1.8e12; Date.now = () => T;
require(process.argv[1]);
const M = window.KASKAD_MOCK;
const call = (p, b, m) => M.fetch("api/gw/nodes" + p, { method: m || "POST", body: typeof b === "string" ? b : JSON.stringify(b || {}) }).then((r) => r.json());
const run = async (host, value) => {
  const a = await call("/add", { host, auth: "password" }), sid = a.sid;
  T += 1000; await call("/add/state", { sid });
  await call("/add/answer", { sid, step: "fp", value: 1 });
  await call("/add/password", sid + "\npw");
  T += 2000; await call("/add/state", { sid });
  await call("/add/answer", { sid, step: "what", value: Object.assign({ accept_terms: true, gv_mode: "lite", ga_mode: "lite" }, value) });
  T += 3000; await call("/add/state", { sid });
  T += 2000; const st = (await call("/add/state", { sid })).state;
  T += 30000; const l = await call("", null, "GET");
  const n = l.nodes.find((x) => x.id === st.node);
  return { step: st.step, fams: n.exits.map((e) => e.kind + e.family).sort(), k6: l.kaskad_v6 };
};
(async () => {
  const out = {};
  out.both = await run("192.0.2.41", { products: ["goamnezia", "govless"], families: null });
  out.four = await run("192.0.2.42", { products: ["goamnezia", "govless"], families: [4] });
  out.none = await run("192.0.2.43", { products: ["govless"], families: [4, 6], addr6: "none" });
  console.log(JSON.stringify(out));
})().catch((e) => { console.error("FAIL", e); process.exit(1); });
"""
        out = run_node(script, os.path.join(STATIC, "dev-mock-nodes.js"))
        self.assertEqual(out["both"], {"step": "started", "fams": ["awg4", "awg6", "vless4", "vless6"], "k6": False})
        self.assertEqual(out["four"]["fams"], ["awg4", "vless4"])
        self.assertEqual(out["none"]["fams"], ["vless4"])

    def test_the_reality_line_says_why(self):
        """п. 7: Reality is not «easier to notice» — its traffic is easier to detect and block."""
        ru, en = i18n("pages/nodes-i18n-ru.js"), i18n("pages/nodes-i18n-en.js")
        self.assertIn("проще распознать и заблокировать", ru["nw.gvLiteNow"])
        self.assertIn("easier to detect and block", en["nw.gvLiteNow"])


# ── stand 3.3.7.22 (T-release-33722 §1b, §8a, §5): the small notes ──────────────────────────────────────────────────

class ProtoTagsTest(unittest.TestCase):
    """§1b: «рекомендуем» stood next to «Недоступно» on the AWG cards of a server without the core."""

    def test_recommended_only_when_the_card_can_be_chosen(self):
        js = read("setup/setup.js")
        view = jsparts.assign(js, "VIEW.protocols")
        self.assertIn("const tags = protoTags(p, off || p.installed);", view)    # disabled — the same as of the choice
        self.assertIn("disabled: off || p.installed", view)
        self.assertNotIn("arr(p.tags)", view)                                     # the card draws the filtered tags only
        if not shutil.which("node"):
            self.skipTest("no node")
        got = run_node("const arr = (x) => Array.isArray(x) ? x : []; const t = (k) => ({ 'pr.tagRec': 'рекомендуем' })[k] || k;\n"
                       + jsparts.function(js, "protoTags") + "\nconst p = { tags: ['рекомендуем', 'слабое шифрование'] };\n"
                       "console.log(JSON.stringify([protoTags(p, false), protoTags(p, true), protoTags({}, true)]));")
        self.assertEqual(got, [["рекомендуем", "слабое шифрование"], ["слабое шифрование"], []])


if __name__ == "__main__":
    unittest.main()
