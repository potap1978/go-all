"""3.3.7.17 «Несколько IP», Ш7а (SPEC-R4 §8.1, D-3317-mip-r1): страница «Адреса» панели — «Приём» из трёх у IPv4 с
замками, номера «адрес N», блок «Выдача» (как раздавать, «Строки IPv6», «Пользователи по адресам», «Забрали новое»),
окно «Что изменится» по прогону ?dry=1 (прогон → окно → запись — ChangeFlowTest, REV-3317-Sh7a), мок записей role /
give, «Режим стрима» на данных выдачи.

Без Chrome: решения части — в node над ответом GET (part.pure.withDoc с заглушками el/t/U), мок — в node с заглушкой
базового fetch, режим стрима — stream.js в vm. Вид — снимки мока и детектор (stand/logs/R-3317-Sh7a.md)."""

import json
import os
import re
import shutil
import subprocess
import unittest

from tests.test_332f_give import STATIC as STATIC_DIR, read

HAS_NODE = bool(shutil.which("node"))
ADR_JS = os.path.join(STATIC_DIR, "pages", "addresses.js")

S10, S20, S30, S40, S50, S6 = "192.0.2.10", "192.0.2.20", "192.0.2.30", "192.0.2.40", "192.0.2.50", "2001:db8:10::5"


def row(ip, code, n=None, *more):
    return {"ip": ip, "n": n, "codes": [code] + list(more)}


def item(n, ip, users, fam=4, acts=True, why=None, client=False):
    return {"n": n, "fam": fam, "ip": ip, "acts": acts, "why": why, "users": users, "pinned": 0, "files": 0, "client": client}


def base_doc():
    """Сцена доски kaskad-mip r1 (А1/А2): .10 — адрес для клиентов, .20 и .30 выдаются, .40 резерв без пути наружу, .50 нет
    на сервере, IPv6 ::5 выдаётся. Пользователей 17 / 29 / 31 — числа, которых нет среди номеров и адресов."""
    return {
        "addresses": [{"ip": S10, "primary": True, "route_ok": True, "found": True}, {"ip": S20, "route_ok": True, "found": True},
                      {"ip": S30, "route_ok": True, "found": True}, {"ip": S40, "route_ok": False, "found": True}, {"ip": S50}],
        "addresses6": [{"ip": S6}],
        "mip": {"primary": S10},
        "page": {"v4": [row(S10, "accept_give", 1, "lock_host"), row(S20, "accept_give", 2), row(S30, "accept_give", 3),
                        row(S40, "reserve", 5), row(S50, "off", None, "gone")],
                 "v6": [row(S6, "accept_give", 4)]},
        "give": {"mode": "mix", "mode_src": "default", "v6": "on", "v6_src": "auto",
                 "host": {"n": 1, "fam": 4, "ip": S10, "host": None}, "warn": [],
                 "items": [item(1, S10, 17, client=True), item(2, S20, 29), item(3, S30, 31), item(4, S6, 77, fam=6)],
                 "seen": {"since": 0, "fresh": 7, "total": 9, "stale": [{"id": "u-1", "name": "Ольга", "days": 3}]}},
        "nums": {"next": 6, "items": [{"ip": S10, "n": 1}, {"ip": S20, "n": 2}, {"ip": S30, "n": 3}, {"ip": S6, "n": 4}, {"ip": S40, "n": 5}]},
    }


# заглушки окружения части: el — дерево {tag, a, kids}, t — ключ и параметры, U — узлы с текстом, K.icon — значок с размером
HARNESS = r"""
const fs = require("fs");
function mk(tag, a, ...kids) {
  const o = { tag, a: Object.assign({}, a || {}), kids: [], style: {}, addEventListener() {}, setAttribute(k, v) { o.a[k] = v; },
    append(...c) { c.forEach(push); }, appendChild(c) { push(c); return c; }, classList: { add() {}, remove() {}, toggle() {} } };
  function push(k) { if (k === null || k === undefined || k === false) return; if (Array.isArray(k)) { k.forEach(push); return; } o.kids.push(k); }
  if (o.a.text !== undefined && o.a.text !== null) o.kids.push(String(o.a.text));
  kids.forEach(push);
  return o;
}
const t = (k, p) => (p ? k + JSON.stringify(p) : k);
const U = new Proxy({}, { get: () => (...a) => mk("u", {}, ...a.filter((x) => typeof x === "string")) });
let part = null;
global.window = { KaskadPanel: { el: mk, t, U, tn: (k, n) => k + ":" + n, icon: (n, s) => mk("svg", { "data-ic": n, "data-s": String(s) }),
  isPhone: () => false, R: {}, part(n, d) { part = d; } } };
eval(fs.readFileSync(process.env.ADR_JS, "utf8"));
const txt = (o) => (typeof o === "string" ? o : o && o.kids ? o.kids.map(txt).join(" ") : "");
const byCls = (o, c, out = []) => { if (o && typeof o === "object") { if (String(o.a.class || "").split(/\s+/).indexOf(c) >= 0) out.push(o); o.kids.forEach((k) => byCls(k, c, out)); } return out; };
const byAttr = (o, k, out = []) => { if (o && typeof o === "object") { if (o.a[k] !== undefined) out.push(o); o.kids.forEach((x) => byAttr(x, k, out)); } return out; };
const DOC = JSON.parse(process.env.DOC);
const out = part.pure.withDoc(DOC, (P) => { %s });
process.stdout.write(JSON.stringify(out === undefined ? null : out));
"""


def run_part(doc, body):
    env = dict(os.environ, ADR_JS=ADR_JS, DOC=json.dumps(doc))
    r = subprocess.run(["node", "-e", HARNESS % body], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env)
    if r.returncode != 0:
        raise AssertionError(r.stderr.decode("utf-8", "replace")[-800:])
    return json.loads(r.stdout.decode("utf-8"))


def find_row(doc, ip):
    for r in doc["page"]["v4"] + doc["page"]["v6"]:
        if r["ip"] == ip:
            return r
    raise KeyError(ip)


class ApiDryTest(unittest.TestCase):
    """API.addresses: роль адреса и выдача сервера — с прогоном ?dry=1 (ничего не пишет, «Что изменится»)."""

    def test_role_and_give_take_dry(self):
        app = read("app.js")
        m = re.search(r"\n    addresses: \{(.*?)\n    \},", app, re.S)
        self.assertTrue(m, "нет API.addresses")
        blk = m.group(1)
        self.assertRegex(blk, r'role: \(b, dry\) => request\("PUT", "/api/gw/addresses/role" \+ \(dry \? "\?dry=1" : ""\), b\)')
        self.assertRegex(blk, r'give: \(b, dry\) => request\("PUT", "/api/gw/addresses/give" \+ \(dry \? "\?dry=1" : ""\), b\)')


@unittest.skipUnless(HAS_NODE, "нет node: решения «Приёма» не проверены")
class InModelTest(unittest.TestCase):
    """«Приём» у IPv4 — из трёх (принимать и выдавать · только принимать · не принимать); замки с причиной."""

    def model(self, doc, ip):
        return run_part(doc, "return P.inModel(%s);" % json.dumps(find_row(doc, ip)))

    def locked(self, m):
        return sorted(k for k, v in m["lock"].items() if v)

    def test_three_options_for_ipv4(self):
        m = self.model(base_doc(), S20)
        self.assertEqual(m["opts"], ["accept_give", "reserve", "off"])
        self.assertEqual(self.locked(m), [])                    # выдаётся и действует — всё открыто

    def test_client_address_cannot_be_reserve_or_off(self):
        m = self.model(base_doc(), S10)
        self.assertEqual(self.locked(m), ["off", "reserve"])
        self.assertEqual(m["whys"][0]["k"], "adr.lock.hostRole")

    def test_client_address_by_a_record(self):
        d = base_doc()                                          # адрес для клиентов — домен, .10 из его A-записи
        d["give"]["host"] = {"n": None, "fam": 4, "ip": None, "host": "example.com"}
        d["page"]["v4"][0]["codes"] = ["accept_give"]
        d["give"]["items"][0] = item(None, None, 17, client=True)
        d["give"]["items"].append(item(1, S10, 0, acts=False, why="host_dns"))
        self.assertEqual(self.locked(self.model(d, S10)), ["off", "reserve"])

    def test_no_route_locks_giving(self):
        m = self.model(base_doc(), S40)
        self.assertEqual(self.locked(m), ["accept_give"])
        self.assertEqual(m["whys"][0]["k"], "adr.lock.noRouteGive")

    def test_gone_address_locks_both_accepting_values(self):
        m = self.model(base_doc(), S50)
        self.assertEqual(self.locked(m), ["accept_give", "reserve"])
        self.assertEqual(m["whys"][0]["k"], "adr.lock.gone")

    def test_panel_address_cannot_be_off(self):
        d = base_doc()
        find_row(d, S20)["codes"].append("lock_panel")
        self.assertEqual(self.locked(self.model(d, S20)), ["off"])

    def test_pressed_value_is_the_row_code(self):
        # З-2 REV-3317-Sh1: строки IPv4 с codes[0] accept_give / reserve — нажато своё значение (не «ничего»), замок —
        # aria-disabled со значком 14
        d = base_doc()
        got = run_part(d, "return [%s].map((r) => byAttr(P.detBlock(r), 'data-adr-in').map((b) => [b.a['data-adr-in'], "
                          "b.a['aria-pressed'], b.a['aria-disabled'], byAttr(b, 'data-ic').map((i) => i.a['data-s']).join()]));"
                       % ", ".join(json.dumps(find_row(d, ip)) for ip in (S20, S40, S10)))
        self.assertEqual(got[0], [["accept_give", "true", "false", ""], ["reserve", "false", "false", ""], ["off", "false", "false", ""]])
        self.assertEqual(got[1], [["accept_give", "false", "true", "14"], ["reserve", "true", "false", ""], ["off", "false", "false", ""]])
        self.assertEqual(got[2], [["accept_give", "true", "false", ""], ["reserve", "false", "true", "14"], ["off", "false", "true", "14"]])

    def test_legacy_accept_reads_as_reserve(self):
        d = base_doc()                                          # "accept" (до 3.3.7.17: «принимать» без выдачи)
        find_row(d, S40)["codes"] = ["accept"]
        self.assertEqual(run_part(d, "return P.giveLane(%s);" % json.dumps(find_row(d, S40))), ["", "adr.lv.reserve"])

    def test_recorded_but_idle_says_why(self):
        d = base_doc()
        d["give"]["items"][1] = item(2, S20, 0, acts=False, why="no_route")
        m = self.model(d, S20)
        self.assertEqual(self.locked(m), [])
        self.assertEqual(m["whys"][-1]["k"], "adr.give.idle")
        self.assertEqual(m["whys"][-1]["v"], {"why": "adr.give.why.no_route"})


@unittest.skipUnless(HAS_NODE, "нет node: дорожки не проверены")
class LanesTest(unittest.TestCase):
    """Полоса ролей: дорожка «Выдача» у всех адресов, доли пользователей в ней нет (D-3317-mip-r1, решение 1)."""

    def test_give_lane_values(self):
        d = base_doc()
        got = run_part(d, "return [%s].map((r) => P.giveLane(r));" % ", ".join(json.dumps(find_row(d, ip)) for ip in (S10, S20, S40, S50)))
        self.assertEqual(got, [["on", "adr.lv.giveHost"], ["on", "adr.lv.give"], ["", "adr.lv.reserve"], ["", "adr.lv.no"]])

    def test_lanes_have_no_users_share(self):
        d = base_doc()
        got = run_part(d, "return P.lanes(%s).map((p) => p[0]);" % json.dumps(find_row(d, S20)))
        self.assertEqual(got, ["in", "give", "out", "panel"])

    def test_map_shows_numbers_not_user_counts(self):
        got = run_part(base_doc(), "const m = P.mapBlock(); return { nums: byCls(m, 'kk-mip-n').map(txt), text: txt(m), "
                                   "lg: txt(byCls(m, 'kk-adr-map__lg')[0]) };")
        self.assertEqual(got["nums"], ["1", "2", "3", "5", "—", "4"])
        for n in ("17", "29", "31", "77"):
            self.assertNotIn(n, got["text"])
        self.assertIn("adr.lane.give", got["lg"])


@unittest.skipUnless(HAS_NODE, "нет node: блок «Выдача» не проверен")
class GiveBlockTest(unittest.TestCase):
    """«Выдача»: полоса «Пользователи по адресам» долями (легенда без чисел), как раздавать, «Строки IPv6», «Забрали
    новое»; один выдаваемый — строкой; give: null — блока нет."""

    BODY = ("const g = P.giveBlock(); if (!g) return null; const ub = byCls(g, 'kk-mip-ub');"
            "return { text: txt(g), lg: byCls(g, 'kk-mip-ub__lg').map(txt), aria: byCls(g, 'kk-mip-ub__bar').map((b) => b.a['aria-label']),"
            " flex: ub.length ? byCls(byCls(ub[0], 'kk-mip-ub__bar')[0], 'kk-mip-ub__s').map((s) => s.style.flex) : [],"
            " modes: byAttr(g, 'data-adr-mode').map((b) => [b.a['data-adr-mode'], b.a['aria-checked']]),"
            " v6: byAttr(g, 'data-adr-v6').map((b) => [b.a['data-adr-v6'], b.a['aria-pressed']]) };")

    def test_full_block(self):
        got = run_part(base_doc(), self.BODY)
        self.assertEqual(got["flex"], ["17 1 0", "29 1 0", "31 1 0"])          # доли — CSSOM, не атрибут style
        for lg in got["lg"]:
            for n in ("17", "29", "31", "77"):
                self.assertNotIn(n, lg)                                        # легенда без чисел (решение 1)
        self.assertIn(S20, got["lg"][0])
        self.assertIn("29", got["aria"][0])                                    # числа — для чтения с экрана
        self.assertEqual(got["modes"], [["one", "false"], ["mix", "true"], ["all", "false"]])
        self.assertIn("adr.def", got["text"])                                  # «· по умолчанию», режим не выбран
        self.assertEqual(got["v6"], [["on", "true"], ["off", "false"]])
        self.assertIn("adr.v6.now", got["text"])                               # «Строки IPv6» — по умолчанию (Р-6)
        self.assertIn('adr.of{"n":9}', got["text"])                            # «Забрали новое» 7 из 9
        self.assertIn("adr.pl.cap", got["text"])

    def test_own_mode_has_no_default_mark(self):
        d = base_doc()
        d["give"].update({"mode": "all", "mode_src": "own", "v6_src": "own"})
        got = run_part(d, self.BODY)
        self.assertNotIn("adr.def", got["text"])
        self.assertNotIn("adr.v6.now", got["text"])
        self.assertIn('adr.ub.all{"n":3}', got["text"])

    def test_single_address_is_one_line(self):
        d = base_doc()
        d["give"]["items"] = [item(1, S10, 23, client=True), item(2, S20, 0, acts=False, why="off")]
        d["page"]["v6"] = []
        got = run_part(d, self.BODY)
        self.assertIn("adr.one2", got["text"])
        self.assertIn(S10, got["text"])
        self.assertEqual(got["modes"], [])
        self.assertEqual(got["lg"], [])

    def test_not_built(self):
        d = base_doc()
        d["give"] = None
        self.assertIsNone(run_part(d, self.BODY))

    def test_dns_unknown_warning(self):
        d = base_doc()
        d["give"]["warn"] = ["dns_unknown"]
        d["give"]["host"] = {"n": None, "fam": 4, "ip": None, "host": "example.com"}
        self.assertIn('adr.warn.dns_unknown{"dom":"example.com"}', run_part(d, self.BODY)["text"])


@unittest.skipUnless(HAS_NODE, "нет node: полоски окна не проверены")
class BarsTest(unittest.TestCase):
    """Окно «Что изменится»: «сейчас» — users выдачи, «после» — по уникальным пользователям из changes.addr."""

    def bars(self, addr):
        return run_part(base_doc(), "return P.barsOf(%s);" % json.dumps(addr))

    def mv(self, dev, uid, b, a):
        return {"device": {"id": dev, "name": dev}, "user": {"id": uid, "name": uid}, "before": {"n": b, "fam": 4}, "after": {"n": a, "fam": 4}}

    def test_unique_users_move(self):
        got = self.bars([self.mv("d1", "u1", 2, 1), self.mv("d2", "u1", 2, 1), self.mv("d3", "u2", 3, 1), self.mv("d4", "u3", 3, 3)])
        self.assertEqual(got["N"], 77)
        self.assertEqual([(r["n"], r["b"], r["a"]) for r in got["rows"]], [(1, 17, 19), (2, 29, 28), (3, 31, 30)])

    def test_caption_on_one_x(self):
        # подпись «Пользователи по адресам» — над рамкой gx-chg, а не в ней (D-3317-mip-r1, замечание 1: 460 / 444)
        got = run_part(base_doc(), "const B = P.barsOf(%s); const e = P.barsEl(B); return [e.map((x) => x.a.class), "
                                   "byCls(e[1], 'kk-adr-dh').length, byCls(e[1], 'kk-rg__row').length];" % json.dumps([self.mv("d1", "u1", 2, 1)]))
        self.assertEqual(got, [["kk-adr-dh", "gx-chg lv-chg kk-mip-chg"], 0, 3])

    def test_no_moves_no_bars(self):
        self.assertIsNone(self.bars([]))
        self.assertIsNone(self.bars([self.mv("d1", "u1", 2, 2)]))

    def test_all_listed_every_address_has_everyone(self):
        # REV-3317-Sh7a З-1: «все списком» — «после» у каждого выдаваемого IPv4 все пользователи, changes.addr не в счёт
        got = run_part(base_doc(), "return P.barsOf(%s, true);" % json.dumps([self.mv("d1", "u1", 2, 1)]))
        self.assertEqual([(r["n"], r["b"], r["a"]) for r in got["rows"]], [(1, 17, 77), (2, 29, 77), (3, 31, 77)])
        d = base_doc()
        d["give"]["items"] = [item(1, S10, 17, client=True)]
        self.assertIsNone(run_part(d, "return P.barsOf([], true);"))            # один адрес — менять нечего


# «прогон → окно → запись» (REV-3317-Sh7a С-1): часть строится целиком над заглушками DOM, K.openDialog, K.toast и
# K.API.addresses (основа — stand/logs/pull-3317-7a/rev-harness/flow.js). Шаги сцены — нажатия (строка, «Приём», режим,
# «Строки IPv6») и кнопки окон по номеру; ответы API — по порядку вызовов. Журнал — список событий
FLOW = r"""
const fs = require("fs");
function mk(tag, a, ...kids) {
  const o = { tag, a: Object.assign({}, a || {}), kids: [], style: { setProperty() {} }, ls: {}, dataset: {},
    addEventListener(e, f) { (o.ls[e] = o.ls[e] || []).push(f); }, setAttribute(k, v) { o.a[k] = v; }, getAttribute(k) { return o.a[k]; },
    removeAttribute(k) { delete o.a[k]; }, append(...c) { c.forEach(push); }, appendChild(c) { push(c); return c; },
    classList: { add() {}, remove() {}, toggle() {} }, focus() {} };
  function push(k) { if (k === null || k === undefined || k === false) return; if (Array.isArray(k)) { k.forEach(push); return; } o.kids.push(k); }
  if (o.a.text !== undefined && o.a.text !== null) o.kids.push(String(o.a.text));
  kids.forEach(push);
  return o;
}
const txt = (o) => (typeof o === "string" ? o : o && o.kids ? o.kids.map(txt).join(" ") : "");
const byAttr = (o, k, v, out = []) => { if (o && typeof o === "object" && o.a) { if (o.a[k] !== undefined && (v === undefined || o.a[k] === v)) out.push(o); o.kids.forEach((x) => byAttr(x, k, v, out)); } return out; };
const byCls = (o, c, out = []) => { if (o && typeof o === "object" && o.a) { if (String(o.a.class || "").split(/\s+/).indexOf(c) >= 0) out.push(o); o.kids.forEach((k) => byCls(k, c, out)); } return out; };
const t = (k, p) => (p ? k + JSON.stringify(p) : k);
const SCN = JSON.parse(process.env.SCN), D = JSON.parse(process.env.DOC);
const log = [], dialogs = [];
let call = 0;
const api = (name) => (b, dry) => {
  log.push({ ev: "api", name, dry: !!dry, body: b });
  const r = SCN.answers[call++] || { ok: { ok: true, text: "ok" } };
  return r.err ? Promise.reject(Object.assign(new Error(r.err.message || "e"), r.err)) : Promise.resolve(r.ok);
};
const U0 = { btn: (label, kind, fn) => { const b = mk("button", { "data-kind": kind }, label); b.fn = fn; return b; } };
const U = new Proxy(U0, { get: (o, k) => o[k] || ((...a) => mk("u", {}, ...a.filter((x) => typeof x === "string"))) });
global.document = { activeElement: null, createElementNS: (ns, tg) => mk(tg, {}), createTextNode: (s) => String(s) };
const K = { el: mk, t, U, tn: (k, n) => k + ":" + n, icon: (n) => mk("svg", { "data-ic": n }), isPhone: () => false, R: {}, rehead() {}, refresh() {},
  loadAll: () => Promise.resolve(), alertSub: () => () => {}, goNav() {}, toast: (a, b, kind) => log.push({ ev: "toast", kind, title: a }),
  API: { addresses: { get: () => { log.push({ ev: "get" }); return Promise.resolve(D); }, role: api("role"), give: api("give"), in: api("in"), in6: api("in6"), reset: api("reset") } },
  openDialog: (o) => {
    const blk = { a: {}, kids: o.blocks };
    const d = { o, box: { classList: { add() {} } }, foot: [], setFoot(f) { d.foot = f; }, close() { o.onClose && o.onClose(); } };
    dialogs.push(d);
    log.push({ ev: "dialog", title: o.title, tone: o.tone || "", text: txt(blk), back: byCls(blk, "kk-mip-back__c").map(txt),
      nums: byCls(blk, "kk-rg__num").map((x) => txt(x.kids[0])) });
    return d;
  },
  part(n, d) { K.P = d; } };
global.window = { KaskadPanel: K };
eval(fs.readFileSync(process.env.ADR_JS, "utf8"));
const box = { kids: [], replaceChildren(...k) { box.kids = k; }, querySelector: () => null, querySelectorAll: () => [], classList: { toggle() {} }, contains: () => false, closest: () => null };
const tree = () => ({ a: {}, kids: box.kids });
const tick = () => new Promise((r) => setImmediate(r));             // все обещания заглушек уже исполнены — не ожидание по времени
const press = (k, v) => { const b = byAttr(tree(), k, v)[0]; if (!b) throw new Error("нет " + k + "=" + v); b.ls.click[0](); };
(async () => {
  K.P.build(box); await tick();
  for (const s of SCN.steps) {
    if (s.row) press("data-adr-row", s.row);
    else if (s.in) press("data-adr-in", s.in);
    else if (s.mode) press("data-adr-mode", s.mode);
    else if (s.v6) press("data-adr-v6", s.v6);
    else if (s.pick !== undefined) {
      const d = dialogs[dialogs.length - 1];
      if (!d) { log.push({ ev: "nodialog" }); break; }
      log.push({ ev: "foot", btns: d.foot.map((b) => [txt(b).trim(), b.a["data-kind"]]) });
      d.foot[s.pick].fn();
    }
    await tick(); await tick();
  }
  await tick();
  process.stdout.write(JSON.stringify(log));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def run_flow(doc, steps, answers):
    env = dict(os.environ, ADR_JS=ADR_JS, DOC=json.dumps(doc), SCN=json.dumps({"steps": steps, "answers": answers}))
    r = subprocess.run(["node", "-e", FLOW], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env)
    if r.returncode != 0:
        raise AssertionError(r.stderr.decode("utf-8", "replace")[-800:])
    return json.loads(r.stdout.decode("utf-8"))


def mv(dev, uid, b, a):
    return {"device": {"id": dev, "name": dev}, "user": {"id": uid, "name": uid}, "before": {"n": b, "fam": 4}, "after": {"n": a, "fam": 4}}


def dry(addr=(), reissue=(), confirm=(), ver="v1"):
    return {"ok": {"ok": True, "dry": True, "ver": ver, "changes": {"addr": list(addr), "reissue": list(reissue)}, "confirm": list(confirm)}}


DRY0 = dry()                                                         # никто не переезжает, спрашивать нечего
RE1 = {"device": {"id": "d1", "name": "Телефон"}, "user": {"id": "u1", "name": "Ольга"}, "kinds": ["vless"], "hard": True}
DRY_OFF = dry([mv("d1", "u1", 2, 1)], [RE1], ["На адресе 2 ещё 1 устройство"])
DRY_MOVE = dry([mv("d1", "u1", 2, 1)])                                # переезд без вопроса сервера
OK = {"ok": {"ok": True, "text": "записано"}}
ASK = {"err": {"status": 409, "code": "confirm", "message": "нужно", "data": {"need": "confirm", "consequences": ["xray перезапустится"], "devices": []}}}
OFF20 = [{"row": S20}, {"in": "off"}]


@unittest.skipUnless(HAS_NODE, "нет node: окно «Что изменится» не проверено")
class ChangeFlowTest(unittest.TestCase):
    """REV-3317-Sh7a С-1: запись «Приёма» и «Выдачи» идёт только через прогон ?dry=1 и окно согласия; yes — только если
    прогон его просил; «Отмена» ничего не пишет. Без окна или с yes на каждую запись проверки падают."""

    @staticmethod
    def doc(**give):
        d = base_doc()
        d["ver"] = "v1"
        d["give"].update(give)
        return d

    def flow(self, steps, answers, doc=None):
        return run_flow(doc or self.doc(), steps, answers)

    @staticmethod
    def of(log, ev, **kw):
        return [e for e in log if e["ev"] == ev and all(e.get(k) == v for k, v in kw.items())]

    def writes(self, log):
        return [e["body"] for e in self.of(log, "api", dry=False)]

    def test_dry_first_without_ver_and_yes(self):
        log = self.flow(OFF20, [DRY0, DRY0, OK])
        calls = self.of(log, "api")
        self.assertEqual([(c["dry"], c["body"]) for c in calls[:2]], [(True, {"ip": S20, "role": "off"}), (True, {"ip": S20, "role": "reserve"})])

    def test_nothing_changes_writes_at_once_without_yes(self):
        log = self.flow(OFF20, [DRY0, DRY0, OK])
        self.assertEqual(self.of(log, "dialog"), [])
        self.assertEqual(self.writes(log), [{"ip": S20, "role": "off", "ver": "v1"}])

    def test_consequences_open_the_window_cancel_writes_nothing(self):
        log = self.flow(OFF20 + [{"pick": 0}], [DRY_OFF, DRY0])
        dl = self.of(log, "dialog")
        self.assertEqual(len(dl), 1)
        self.assertIn("На адресе 2 ещё 1 устройство", dl[0]["text"])
        self.assertEqual(self.of(log, "foot")[0]["btns"], [["c.cancel", "tertiary"], ["adr.btn.off", "danger"], ["adr.btn.reserve", "primary"]])
        self.assertEqual(self.writes(log), [])

    def test_consent_sends_yes_only_when_the_dry_run_asked(self):
        log = self.flow(OFF20 + [{"pick": 1}], [DRY_OFF, DRY0, OK])
        self.assertEqual(self.writes(log), [{"ip": S20, "role": "off", "yes": True, "ver": "v1"}])
        log = self.flow(OFF20 + [{"pick": 1}], [DRY_MOVE, DRY0, OK])
        self.assertEqual(len(self.of(log, "dialog")), 1)
        self.assertEqual(self.writes(log), [{"ip": S20, "role": "off", "ver": "v1"}])

    def test_reserve_is_written_without_yes_server_asks_its_own(self):
        # З-2: окно показало последствия «Не принимать»; резерв — без yes, свой вопрос сервер задаёт окном ask
        dres = dry(confirm=["Резерв: 1 устройство выдать заново"])
        log = self.flow(OFF20 + [{"pick": 2}, {"pick": 1}], [DRY_OFF, dres, ASK, OK])
        self.assertEqual(self.writes(log), [{"ip": S20, "role": "reserve", "ver": "v1"}, {"ip": S20, "role": "reserve", "yes": True, "ver": "v1"}])
        ask = self.of(log, "dialog")[1]
        self.assertEqual(ask["title"], 'adr.dlg.reserve{"ip":"%s"}' % S20)
        self.assertIn("xray перезапустится", ask["text"])
        self.assertEqual(self.of(log, "foot")[1]["btns"][1], ["adr.btn.reserve", "primary"])

    def test_refused_dry_run_shows_words_writes_nothing(self):
        err = {"err": {"status": 409, "code": "panel_out", "message": "Панель открыта по этому адресу"}}
        log = self.flow(OFF20, [err, DRY0])
        dl = self.of(log, "dialog")
        self.assertEqual(len(dl), 1)
        self.assertEqual(dl[0]["tone"], "danger")
        self.assertIn("Панель открыта по этому адресу", dl[0]["text"])
        self.assertEqual(self.writes(log), [])

    def test_server_asks_after_the_window_then_yes(self):
        log = self.flow(OFF20 + [{"pick": 1}, {"pick": 1}], [DRY_MOVE, DRY0, ASK, OK])
        self.assertEqual(self.writes(log), [{"ip": S20, "role": "off", "ver": "v1"}, {"ip": S20, "role": "off", "yes": True, "ver": "v1"}])
        self.assertIn("xray перезапустится", self.of(log, "dialog")[1]["text"])
        self.assertEqual(self.of(log, "foot")[1]["btns"][1], ["adr.btn.off", "danger"])          # П-3: как в окне А4

    def test_empty_or_foreign_dry_answer_writes_nothing(self):
        # П-1: прогон — только ответ с dry: true
        for bad in ({}, {"ok": True, "changes": {}, "confirm": []}):
            log = self.flow(OFF20, [{"ok": bad}, {"ok": bad}, OK])
            self.assertEqual(self.writes(log), [], bad)
            self.assertEqual([(e["kind"], e["title"]) for e in self.of(log, "toast")], [("danger", "adr.errT")], bad)

    def test_dry_run_of_another_version_rereads(self):
        # П-7: документ сменился между чтением и прогоном — перечитать, без записи и без окна
        log = self.flow(OFF20, [dry(ver="v2"), dry(ver="v2"), OK])
        self.assertEqual(self.writes(log), [])
        self.assertEqual(self.of(log, "dialog"), [])
        self.assertEqual([e["title"] for e in self.of(log, "toast")], ["adr.changed"])
        self.assertEqual(len(self.of(log, "get")), 2)

    def test_back_is_the_exact_command(self):
        # З-3: «Как вернуть» — прежнее значение командой ядра; reset — нигде; in --all — только у «Не принимать»
        cases = [([{"row": S20}, {"in": "reserve"}], "kaskadctl gw addresses role %s give" % S20),
                 (OFF20, "kaskadctl gw addresses in --all"),
                 ([{"mode": "all"}], "kaskadctl gw addresses give --mode mix"),
                 ([{"v6": "off"}], "kaskadctl gw addresses give --v6 auto")]
        for steps, want in cases:
            log = self.flow(steps + [{"pick": 0}], [DRY_MOVE, DRY0])
            dl = self.of(log, "dialog")
            self.assertEqual(len(dl), 1, steps)
            self.assertEqual(dl[0]["back"], [want], steps)
        res = self.doc()
        res["page"]["v4"][2] = row(S30, "reserve", 3)
        log = self.flow([{"row": S30}, {"in": "accept_give"}, {"pick": 0}], [DRY_MOVE], res)
        self.assertEqual(self.of(log, "dialog")[0]["back"], ["kaskadctl gw addresses role %s reserve" % S30])
        log = self.flow([{"v6": "on"}, {"pick": 0}], [DRY_MOVE], self.doc(v6="off", v6_src="own"))
        self.assertEqual(self.of(log, "dialog")[0]["back"], ["kaskadctl gw addresses give --v6 off"])

    def test_all_listed_gives_every_address_to_everyone(self):
        # З-1: «Все списком» — у каждого выдаваемого IPv4 «после» все 77, как на доске a4-mode; из «микса» строка
        # пользователя переезжает на адрес для клиентов — так и сказано
        cf = ["Выдача сменится: подписки 2 пользователей переедут на другой адрес"]
        log = self.flow([{"mode": "all"}, {"pick": 0}], [dry([mv("d1", "u1", 2, 1), mv("d3", "u2", 3, 1)], confirm=cf)])
        dl = self.of(log, "dialog")[0]
        self.assertEqual(dl["nums"], ["77", "77", "77"])
        self.assertIn("adr.chg.rowsMix", dl["text"])
        self.assertNotIn("adr.chg.rows ", dl["text"] + " ")
        one = self.doc(mode="one", items=[item(1, S10, 77, client=True), item(2, S20, 0), item(3, S30, 0), item(4, S6, 77, fam=6)])
        log = self.flow([{"mode": "all"}, {"pick": 0}], [dry(reissue=[RE1], confirm=cf)], one)
        dl = self.of(log, "dialog")[0]
        self.assertEqual(dl["nums"], ["77", "77", "77"])
        self.assertIn("adr.chg.rows", dl["text"])
        self.assertNotIn("adr.chg.rowsMix", dl["text"])

@unittest.skipUnless(HAS_NODE, "нет node: колонка «Пользователи» не проверена")
class UsersShortTest(unittest.TestCase):
    def test_counts_in_the_list(self):
        d = base_doc()
        got = run_part(d, "return [%s].map((r) => P.usersShort(r));" % ", ".join(json.dumps(find_row(d, ip)) for ip in (S20, S6, S40)))
        self.assertEqual(got, ["29", 'adr.ub.v6n{"n":77,"all":77}', "—"])


MOCK_JS = r"""
const fs = require("fs");
const base = () => Promise.resolve(new Response(JSON.stringify({ exits: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
global.location = { search: "?mock=1&adr=give", href: "http://127.0.0.1/index.html?mock=1&adr=give" };
global.window = { KASKAD_MOCK: { fetch: base } };
eval(fs.readFileSync(process.env.MOCK, "utf8").replace(/\}\)\(window\);\s*$/, "})(global.window);"));
const M = global.window.KASKAD_MOCK;
const call = async (method, url, body) => { const r = await M.fetch(url, { method, body: body ? JSON.stringify(body) : undefined }); return [r.status, await r.json()]; };
(async () => {
  const [, d] = await call("GET", "/api/gw/addresses");
  const out = { give: d.give && d.give.mode, nums: d.nums && d.nums.items.length, codes: d.page.v4.map((r) => r.codes[0]) };
  out.dryOff = await call("PUT", "/api/gw/addresses/role?dry=1", { ip: "192.0.2.20", role: "off" });
  out.noVer = (await call("PUT", "/api/gw/addresses/role", { ip: "192.0.2.20", role: "off" }))[0];
  out.host = await call("PUT", "/api/gw/addresses/role?dry=1", { ip: "192.0.2.10", role: "reserve" });
  out.noRoute = await call("PUT", "/api/gw/addresses/role?dry=1", { ip: "192.0.2.40", role: "give" });
  out.ask = await call("PUT", "/api/gw/addresses/role", { ip: "192.0.2.20", role: "off", ver: d.ver });
  out.mode = await call("PUT", "/api/gw/addresses/give?dry=1", { mode: "all" });
  const [, d2] = await call("GET", "/api/gw/addresses");
  out.after = d2.page.v4.map((r) => r.codes[0]);
  out.giveDone = await call("PUT", "/api/gw/addresses/give", { mode: "all", ver: d2.ver, yes: true });
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(HAS_NODE, "нет node: мок записей не проверен")
class MockTest(unittest.TestCase):
    """dev-mock-adr.js отвечает на role / give с ?dry=1 как ядро: прогон без ver и без записи, отказы, 409 confirm."""

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, MOCK=os.path.join(STATIC_DIR, "dev-mock-adr.js"))
        r = subprocess.run(["node", "-e", MOCK_JS], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env)
        if r.returncode != 0:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-800:])
        cls.out = json.loads(r.stdout.decode("utf-8"))

    def test_read(self):
        self.assertEqual(self.out["give"], "mix")
        self.assertEqual(self.out["codes"], ["accept_give", "accept_give", "accept_give", "reserve", "off"])
        self.assertGreaterEqual(self.out["nums"], 4)

    def test_dry_run_writes_nothing(self):
        st, b = self.out["dryOff"]
        self.assertEqual(st, 200)
        self.assertTrue(b["dry"])
        self.assertIn("ver", b)
        self.assertTrue(b["changes"]["addr"])                   # подписки .20 переедут
        self.assertTrue(b["confirm"])                           # устройства с файлами на .20
        self.assertEqual(self.out["after"], self.out["codes"])  # прогоны и 409 ничего не записали

    def test_refusals(self):
        self.assertEqual(self.out["noVer"], 400)
        self.assertEqual(self.out["host"][0], 409)
        self.assertEqual(self.out["host"][1]["data"]["reason"], "host_role")
        self.assertEqual(self.out["noRoute"][1]["data"]["reason"], "no_route")

    def test_confirm_lists_devices(self):
        st, b = self.out["ask"]
        self.assertEqual(st, 409)
        self.assertEqual(b["data"]["need"], "confirm")
        self.assertTrue(b["data"]["devices"])

    def test_mode_dry(self):
        st, b = self.out["mode"]
        self.assertEqual(st, 200)
        self.assertTrue(b["dry"])
        self.assertTrue(b["changes"]["addr"])

    def test_give_toast_in_words(self):
        # REV-3317-Sh7a П-6: тост мока — словами, как у ядра, без кодов all / on
        st, b = self.out["giveDone"]
        self.assertEqual(st, 200)
        self.assertIn("все списком", b["text"])
        self.assertNotRegex(b["text"], r"\b(all|mix|one|on|off)\b")


STREAM_JS = r"""
const fs = require("fs"), vm = require("vm");
const box = { console, Promise, setInterval, clearInterval }; box.globalThis = box;
vm.runInNewContext(fs.readFileSync(process.env.STREAM, "utf8"), box, { filename: "stream.js" });
const K = box.KaskadStream;
K.harvest(JSON.parse(process.env.DOC));
process.stdout.write(JSON.stringify(JSON.parse(process.env.LINES).map((s) => K.scrub(s))));
"""


@unittest.skipUnless(HAS_NODE, "нет node: режим стрима на данных выдачи не проверен")
class StreamTest(unittest.TestCase):
    """В режиме стрима адреса и домен выдачи под маской (реестр из ответа GET), номера и доли — нет."""

    def test_addresses_masked_numbers_kept(self):
        d = base_doc()
        d["give"]["host"] = {"n": None, "fam": 4, "ip": None, "host": "panel.example.com"}
        lines = [S20 + " · адрес 2 · 29 из 77", "адрес 4 · " + S6, "A → " + S30 + " · panel.example.com", "Забрали новое 7 из 9"]
        env = dict(os.environ, STREAM=os.path.join(STATIC_DIR, "stream.js"), DOC=json.dumps(d), LINES=json.dumps(lines))
        r = subprocess.run(["node", "-e", STREAM_JS], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-600:])
        got = json.loads(r.stdout.decode("utf-8"))
        for s in got[:3]:
            for v in (S20, S30, S6, "panel.example.com"):
                self.assertNotIn(v, s)
        self.assertIn("адрес 2 · 29 из 77", got[0])
        self.assertTrue(got[1].startswith("адрес 4 · "))
        self.assertEqual(got[3], lines[3])


class I18nTest(unittest.TestCase):
    """Тексты части: те же ключи в RU и EN, «Пользователи», не «Люди», старые ключи выдачи 3.3.7.15 убраны."""

    @staticmethod
    def keys(name):
        return set(re.findall(r'^\s*"(adr\.[^"]+)":', read("pages/" + name), re.M))

    def test_same_keys(self):
        ru, en = self.keys("addresses-i18n-ru.js"), self.keys("addresses-i18n-en.js")
        self.assertEqual(ru - en, set())
        self.assertEqual(en - ru, set())
        for k in ("adr.num", "adr.nNone", "adr.lock.hostRole", "adr.lock.noRouteGive", "adr.mode.mix", "adr.v6rows", "adr.ub.cap",
                  "adr.seen", "adr.one2", "adr.re", "adr.backIn", "adr.backWas", "adr.chg.rowsMix", "adr.dlg.reserve", "adr.dlg.give2"):
            self.assertIn(k, ru)
        for k in ("adr.gSw", "adr.gLine", "adr.gCap", "adr.lv.giveOn", "adr.lock.host", "adr.dlg.files", "adr.backReset"):
            self.assertNotIn(k, ru)

    def test_users_not_people(self):
        self.assertNotRegex(read("pages/addresses-i18n-ru.js"), r"[Лл]юд")
        self.assertNotRegex(read("pages/addresses-i18n-en.js"), r"\b[Pp]eople\b")


class ViewSourceTest(unittest.TestCase):
    """Вид: значки — шкала 14 / 16 / 20 / 24; цвета долей полосы — в addresses.css; доли без атрибута style."""

    def test_icon_scale(self):
        js = read("pages/addresses.js")                       # и стрелка окна «Перенести роль» (было 18)
        sizes = set(int(x) for x in re.findall(r'K\.icon\([^,()]+, (\d+)\)', js))
        self.assertTrue(sizes)
        self.assertLessEqual(sizes, {14, 16, 20, 24})

    def test_segment_colours(self):
        css = read("addresses.css")
        self.assertRegex(css, r"\.kk-mip-ub__s \{[^}]*background: var\(--accent\)")        # первая доля — акцент
        for i in (2, 3, 4):
            self.assertTrue(re.search(r"\.kk-mip-ub__s--%d \{ background: color-mix" % i, css), "нет цвета доли %d" % i)

    def test_phone_rows_stay_one_line(self):
        # список телефона — плотный, строкой (как 3.3.7.15): «адрес N · метки» не переносится, строки одной высоты
        # (детектор ROWSPREAD 109/73/73 с kk-mrow-full); номер — первым в подписи
        m = re.search(r"\n  function phoneList\(\) \{(.*?)\n  \}", read("pages/addresses.js"), re.S)
        self.assertTrue(m, "нет phoneList()")
        self.assertNotIn("kk-mrow-full", m.group(1))
        self.assertIn('sub: [r.n ? t("adr.num", { n: r.n }) : t("adr.nNone")]', m.group(1))

    def test_layout_rule_knows_the_give_lane(self):
        # tools/k3_layout_check.mjs adrfit: без IPv6 в легенде 2 пустые ячейки (группа, номер) и 5 дорожек — «Выдача»
        # у всех; лишняя — «Срок IPv6» (до 3.3.7.17 порог 5 ронял ?adr=c3 на всех ширинах)
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "tools", "k3_layout_check.mjs"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("lg.children.length > 7) err.push('нет IPv6, а дорожка «Срок IPv6» есть')", js)
        legend = re.search(r'kk-adr-map__lg", "aria-hidden": "true" \}, \[(.*?)\]', read("pages/addresses.js"))
        self.assertTrue(legend)
        self.assertEqual(legend.group(1).count("t(") + legend.group(1).count('""'), 8)   # с IPv6 — 8, без — 7

    def test_no_style_attribute(self):
        js = read("pages/addresses.js")
        self.assertNotRegex(js, r'"style":|\bstyle: \{|setAttribute\("style"')


if __name__ == "__main__":
    unittest.main()
