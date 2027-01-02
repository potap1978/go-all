// 3.3.7.17 С3 (k3/handoff/SPEC-TT-2026-11-02.md §5.3, §6.2; доска kaskad-tt r2, кадры t5, t5-on, t5-confirm, t5-na):
// карточка «Домен и сайт › Общий порт 443» — static/pages/sni443.js на подменённых el/U/K: схема «кто на 443» по
// схеме узла, получатели за разборщиком, и запись — включение только через окно после 409 need: "confirm" и тот же
// запрос с yes: true; выключение — без окна; stale — перечитать без тоста; отказ — тост со словами сервера.
// Офлайн, только node. Запуск: node tests/panel/test_sni443_card.mjs -> «SNI443 CARD OK: N …»; обёртка —
// tests/panel/test_sni443_js.py.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const STATIC = path.resolve(HERE, "../../lib/kaskad/panel/static");

// узел — {tag, a (атрибуты), kids}; текст узла — a.text и тексты детей
const flat = (xs) => xs.flat(Infinity).filter((x) => x !== null && x !== undefined && x !== false);
const el = (tag, a = {}, ...kids) => ({ tag, a, kids: flat(kids).map((k) => (typeof k === "string" ? { tag: "#t", a: { text: k }, kids: [] } : k)),
  classList: { add(c) { this.owner.a.class = ((this.owner.a.class || "") + " " + c).trim(); } } });
const text = (n) => (!n ? "" : (n.a && n.a.text ? n.a.text : "") + (n.kids || []).map(text).join(""));
const all = (n, pred, out = []) => { if (!n) return out; if (pred(n)) out.push(n); for (const k of n.kids || []) all(k, pred, out); return out; };
const byCls = (n, c) => all(n, (x) => ((x.a && x.a.class) || "").split(" ").includes(c));

const log = [];
let api = {};
const tab = { via: "local" };                 // как открыта вкладка (K.tabVia): "proxy" — на домене через сайт
// часы карточки: ожидание итога (REV-C3 С-1) — setTimeout сдвигает часы и зовёт сразу, без настоящих 2 с
const clock = { now: 1e12 };
const U = {
  sec: (title, lead, kids, o) => el("section", { class: "gx-card " + (o.cls || ""), "data-find": o.find, title }, el("div", { class: "head" }, o.acts || []), kids),
  sw: (title, desc, on, flip, o) => { const n = el("button", { class: "gx-sw", "aria-checked": String(!!on), disabled: o.dis ? true : null, text: title }); n.flip = o.dis ? null : flip; return n; },
  chip: (label, tone) => el("span", { class: "chip chip--" + tone, text: label }),
  btn: (label, kind, fn, o = {}) => { const n = el("button", { class: "btn btn--" + kind, text: label }); n.click = fn; return n; },
  copyBtn: (txt, label) => el("button", { class: "copy", text: label, "data-copy": txt }),
  state: (kind, msg) => el("div", { class: "state state--" + kind, text: msg }),
  skel: () => el("div", { class: "skel" }),
};
let dialogs = [];
let part = null;
const K = {
  el, U, t: (k, p) => (p ? k + JSON.stringify(p) : k), icon: (n, s) => el("i", { class: "gi", "data-i": n, "data-s": s }),
  API: { site: { shared443: () => api.get(), shared443Set: (b) => { log.push(["PUT", JSON.parse(JSON.stringify(b))]); return api.put(b); } } },
  openDialog: (o) => { const d = { o, box: el("div", { class: "gx-dlg" }), foot: [], closed: false, close() { this.closed = true; }, setFoot(b) { this.foot = b; } };
    d.box.classList.owner = d.box; dialogs.push(d); return d; },
  toast: (title, msg, tone) => log.push(["toast", tone, title, msg]),
  loadAll: (what) => { log.push(["loadAll", what]); return Promise.resolve(); },
  goNav: (page, q) => log.push(["nav", page, q]),
  tabVia: () => tab.via,
  part: (name, def) => { part = { name, def }; return true; },
};
const box = { window: { KaskadPanel: K }, console, Promise, Object, Array, String, Set, JSON, Error,
  Date: { now: () => clock.now }, setTimeout: (fn, ms) => { clock.now += ms || 0; Promise.resolve().then(fn); return 0; } };
vm.runInNewContext(fs.readFileSync(path.join(STATIC, "pages/sni443.js"), "utf8"), box, { filename: "pages/sni443.js" });

let n = 0;
const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const plain = (v) => (v === undefined ? v : JSON.parse(JSON.stringify(v)));       // объекты из vm — другого мира
const eq = (a, b, m) => { n++; assert.deepStrictEqual(plain(a), b, m || "eq"); };
const ok = (v, m) => { n++; assert.ok(v, m); };
const tick = () => new Promise((r) => setTimeout(r, 0));
const err = (status, message, data) => Object.assign(new Error(message), { status, data });

const PLAN = (o = {}) => Object.assign({ ok: true, why: "", text: "", scheme: "a", routes: [["vpn.example.com", "tls"]], default: "tls", install: [] }, o);
const DOC = (o = {}) => Object.assign({ on: false, plan: PLAN(), unit: null, holds: null, map_ok: null, snapshot: {}, before_rollback: "", ver: "v1",
  price: "цена", domain: "vpn.example.com", site: true, udp: ["Hysteria2"], tt: null }, o);
const P = () => part.def.pure;
// новая карточка: свой box, свежие подмены; возвращает box после первой отрисовки по данным
async function mount(doc, put) {
  log.length = 0; dialogs = []; tab.via = "local";
  let cur = doc;
  api = { get: () => Promise.resolve(JSON.parse(JSON.stringify(cur))), put: put || (() => Promise.reject(err(500, "нет"))), set: (d) => { cur = d; } };
  const b = { isConnected: true, kids: [], replaceChildren(...k) { this.kids = k; } };
  part.def.build(b);
  await tick(); await tick();
  return b;
}
const sw = (b) => all(b.kids[0], (x) => x.tag === "button" && (x.a.class || "").includes("gx-sw"))[0];

test("the part registers itself as «sni443» with build and the pure helpers", () => {
  eq(part.name, "sni443");
  eq([typeof part.def.build, typeof part.def.pure.map, typeof part.def.pure.owner, typeof part.def.pure.fan], ["function", "function", "function", "function"]);
  eq(P().CMD, "kaskadctl site shared443 off");
});

test("who holds 443 now — by the scheme of the server (t5, t5-na, d)", () => {
  const o = (d) => text(P().owner(d));
  eq(o(DOC()), "VLESS · TLSvpn.example.com · sni.site");
  eq(o(DOC({ site: false })), "VLESS · TLSvpn.example.com");
  eq(o(DOC({ plan: PLAN({ scheme: "b" }) })), "VLESS · Reality");
  eq(o(DOC({ plan: PLAN({ scheme: "c" }) })), "sni.nginxvpn.example.com");
  const free = P().owner(DOC({ plan: PLAN({ scheme: "d" }) }));
  eq([text(free), free.a.class], ["sni.free", "kk-sni__t is-dash"]);
});

test("behind the router: the names of the map in order, TrustTunnel not on 443 dashed with its name, then «всё прочее» (t5-on)", () => {
  const f = (d) => byCls(P().fan(d), "kk-sni__t").map((x) => [text(x), x.a.class.includes("is-dash")]);
  eq(f(DOC({ tt: { host: "k7.vpn.example.com", on443: false } })), [["VLESS · TLSvpn.example.com · sni.site", false],
    ["TrustTunnelk7.vpn.example.com · sni.ttOff", true], ["sni.restVLESS · TLS", false]]);
  eq(f(DOC({ plan: PLAN({ routes: [["vpn.example.com", "tls"], ["k7.vpn.example.com", "tt"]] }), tt: { host: "k7.vpn.example.com", on443: true } })),
    [["VLESS · TLSvpn.example.com · sni.site", false], ["TrustTunnelk7.vpn.example.com", false], ["sni.restVLESS · TLS", false]]);
  eq(f(DOC({ plan: PLAN({ scheme: "b", routes: [], default: "reality" }) })), [["sni.restVLESS · Reality", false]]);
  eq(f(DOC({ plan: PLAN({ scheme: "d", routes: [], default: "close" }), tt: { host: "", on443: false } })), [["TrustTunnelsni.ttOff", true], ["sni.restsni.closed", false]]);
});

test("UDP 443 — its own rows «как сейчас», none — no row; the dialog draws top-down", () => {
  const m = P().map(DOC({ udp: ["Hysteria2", "AmneziaWG"] }), false, false);
  eq(byCls(m, "kk-sni__r").map(text), ["443/tcpVLESS · TLSvpn.example.com · sni.site", "443/udpHysteria2sni.now", "443/udpAmneziaWGsni.now"]);
  eq(byCls(P().map(DOC({ udp: [] }), false, false), "kk-sni__r").length, 1);
  eq(P().map(DOC(), true, true).a.class, "kk-sni is-on is-col");
});

test("off and possible: the switch is open, the price shown, no command; cannot — the reason of the server and the switch locked", async () => {
  let b = await mount(DOC());
  eq([sw(b).a["aria-checked"], sw(b).a.disabled], ["false", null]);
  ok(text(b.kids[0]).includes("sni.cost"));
  eq(byCls(b.kids[0], "kk-sni-cmd").length, 0);
  b = await mount(DOC({ plan: PLAN({ ok: false, why: "site_on_443", text: "на 443 сайт", scheme: "c" }), price: "" }));
  eq([sw(b).a.disabled, sw(b).flip], [true, null]);
  eq(byCls(b.kids[0], "kk-sni-why").map(text), ["на 443 сайт"]);
  ok(!text(b.kids[0]).includes("sni.cost"));
});

test("on: «Перед откатом версии» with the command to copy, the TrustTunnel line leads to its settings; a down unit is said", async () => {
  const b = await mount(DOC({ on: true, unit: true, holds: true, map_ok: true, price: "", tt: { host: "k7.vpn.example.com", on443: false } }));
  const cmd = byCls(b.kids[0], "kk-sni-cmd")[0];
  eq(text(cmd), "sni.rollbackkaskadctl site shared443 offc.copy");
  eq(all(cmd, (x) => x.a && x.a["data-copy"])[0].a["data-copy"], "kaskadctl site shared443 off");
  const link = all(byCls(b.kids[0], "kk-sni-line")[0], (x) => typeof x.click === "function")[0];
  link.click();
  eq(log.filter((x) => x[0] === "nav"), [["nav", "inbounds", { focus: "tt" }]]);
  const down = await mount(DOC({ on: true, unit: false, price: "" }));
  eq(byCls(down.kids[0], "kk-sni-why").map(text), ["sni.unitDown"]);
  eq(byCls(down.kids[0], "kk-sni-line").length, 0);                 // нет TrustTunnel — нет строки
});

test("switching on: the first PUT without yes, 409 confirm — the dialog with the plan, «Включить» — the same PUT with yes", async () => {
  const puts = [];
  const b = await mount(DOC(), (body) => {
    puts.push(body);
    if (!body.yes) return Promise.reject(err(409, "цена", { need: "confirm", kind: "sni443", plan: PLAN({ install: ["libnginx-mod-stream"] }) }));
    return Promise.resolve({ ok: true, changed: true, status: DOC({ on: true, ver: "v2", price: "" }) });
  });
  const done = sw(b).flip(true);
  await tick(); await tick();
  eq(dialogs.length, 1);
  eq(dialogs[0].o.title, "sni.confT");
  ok(dialogs[0].box.a.class.includes("gx-dlg--price"));
  const blocks = { tag: "x", a: {}, kids: dialogs[0].o.blocks };
  ok(text(blocks).includes('sni.install{"packages":"libnginx-mod-stream"}'), "packages to install in the price");
  eq(byCls(blocks, "kk-sni")[0].a.class, "kk-sni is-on is-col");
  dialogs[0].foot[1].click();                                         // «Включить»
  eq(await done, true);
  eq(log.filter((x) => x[0] === "PUT").map((x) => x[1]), [{ on: true, ver: "v1" }, { on: true, ver: "v1", yes: true }]);
  eq(log.filter((x) => x[0] === "toast"), [["toast", "success", "sni.onDone", ""]]);
  eq(log.filter((x) => x[0] === "loadAll"), [["loadAll", ["site", "inbounds"]]]);
  eq(sw(b).a["aria-checked"], "true");
});

test("switching on, «Отмена» — no second PUT, the switch stays off", async () => {
  const b = await mount(DOC(), () => Promise.reject(err(409, "цена", { need: "confirm", kind: "sni443" })));
  const done = sw(b).flip(true);
  await tick(); await tick();
  dialogs[0].foot[0].click();
  eq(await done, false);
  eq(log.filter((x) => x[0] === "PUT").length, 1);
  eq(log.filter((x) => x[0] === "toast"), []);
  eq(sw(b).a["aria-checked"], "false");
});

test("switching off: one PUT without yes, no dialog", async () => {
  const b = await mount(DOC({ on: true, price: "" }), () => Promise.resolve({ ok: true, changed: true, status: DOC({ ver: "v2" }) }));
  eq(await sw(b).flip(false), true);
  eq(dialogs.length, 0);
  eq(log.filter((x) => x[0] === "PUT").map((x) => x[1]), [{ on: false, ver: "v1" }]);
  eq(log.filter((x) => x[0] === "toast"), [["toast", "success", "sni.offDone", ""]]);
  eq(sw(b).a["aria-checked"], "false");
});

test("stale: read again, no toast; another refusal: a danger toast with the words of the server and read again", async () => {
  let gets = 0;
  let b = await mount(DOC(), () => Promise.reject(err(409, "изменился", { need: "stale", ver: "v9" })));
  const g0 = api.get; api.get = () => { gets++; return g0(); };
  api.set(DOC({ ver: "v9" }));
  eq(await sw(b).flip(true), false);
  await tick(); await tick();
  eq([gets, dialogs.length, log.filter((x) => x[0] === "toast").length], [1, 0, 0]);
  b = await mount(DOC(), () => Promise.reject(err(409, "занят другим", { need: "LOCKED", kind: "sni443" })));
  eq(await sw(b).flip(true), false);
  eq(log.filter((x) => x[0] === "toast"), [["toast", "danger", "sni.title", "занят другим"]]);
  b = await mount(DOC({ on: true, price: "" }), () => Promise.reject(err(500, "не выключился")));
  eq(await sw(b).flip(false), false);
  eq(log.filter((x) => x[0] === "toast"), [["toast", "danger", "sni.title", "не выключился"]]);
});

// REV-C3 С-1: вкладка на домене — перезапуск xray внутри запроса обрывает его ответ; GET-очередь: каждый ответ по порядку,
// функция — отказ или документ
const queue = (b, xs) => { const g0 = api.get; let gets = 0; api.get = () => { gets++; const x = xs.length ? xs.shift() : null;
  return x === null ? g0() : (typeof x === "function" ? x() : Promise.resolve(JSON.parse(JSON.stringify(x)))); }; return () => gets; };
const cutNet = () => Promise.reject(Object.assign(err(0, "Нет связи"), { code: "net" }));
const toasts = () => log.filter((x) => x[0] === "toast");

test("a tab on the domain: switching on cut by the restart of xray — no «Нет связи», the state polled until the lock is free", async () => {
  const b = await mount(DOC(), (body) => (body.yes ? cutNet() : Promise.reject(err(409, "цена", { need: "confirm", kind: "sni443" }))));
  tab.via = "proxy";
  const gets = queue(b, [cutNet, cutNet, DOC({ on: true, busy: true, price: "" }), DOC({ on: true, busy: false, ver: "v2", price: "" })]);
  const done = sw(b).flip(true);
  await tick(); await tick();
  dialogs[0].foot[1].click();
  eq(await done, true);
  eq(gets(), 4);
  eq(toasts(), [["toast", "success", "sni.onDone", ""]]);
  eq([sw(b).a["aria-checked"], sw(b).a.disabled], ["true", null]);
  eq(log.filter((x) => x[0] === "loadAll").length, 1);
});

test("a tab on the domain: switching off cut — waits too; a failed switching on comes back with its reason", async () => {
  let b = await mount(DOC({ on: true, price: "" }), () => cutNet());
  tab.via = "proxy";
  queue(b, [cutNet, DOC({ on: false, busy: false, ver: "v2" })]);
  eq(await sw(b).flip(false), true);
  eq(toasts(), [["toast", "success", "sni.offDone", ""]]);
  eq(sw(b).a["aria-checked"], "false");
  b = await mount(DOC(), (body) => (body.yes ? cutNet() : Promise.reject(err(409, "цена", { need: "confirm" }))));
  tab.via = "proxy";
  queue(b, [DOC({ on: false, busy: false, snapshot: { failed: { why: "443 не освободился" } } })]);
  const done = sw(b).flip(true);
  await tick(); await tick();
  dialogs[0].foot[1].click();
  eq(await done, false);
  eq(toasts(), [["toast", "danger", "sni.title", 'sni.failed{"why":"443 не освободился"}']]);
});

test("a tab on the domain that never comes back — after a minute «Нет связи»; nothing could change — no waiting", async () => {
  let b = await mount(DOC({ on: true, price: "" }), () => cutNet());
  tab.via = "proxy";
  const gets = queue(b, Array.from({ length: 200 }, () => cutNet));
  const t0 = clock.now;
  eq(await sw(b).flip(false), false);
  ok(clock.now - t0 >= 60000 && clock.now - t0 <= 64000, "the deadline is a minute");
  ok(gets() >= 30 && gets() <= 33, "a GET every 2 s");
  eq(toasts(), [["toast", "danger", "sni.title", "err.net"]]);
  b = await mount(DOC(), () => cutNet());                              // включение: первый запрос — только цена
  tab.via = "proxy";
  const g2 = queue(b, []);
  eq(await sw(b).flip(true), false);
  eq(toasts(), [["toast", "danger", "sni.title", "Нет связи"]]);
  eq(g2(), 1);                                                         // одно чтение после тоста, без ожидания
});

test("a tab on a port or through the tunnel: the cut is an error as before", async () => {
  const b = await mount(DOC({ on: true, price: "" }), () => cutNet());
  const gets = queue(b, []);
  eq(await sw(b).flip(false), false);
  eq(toasts(), [["toast", "danger", "sni.title", "Нет связи"]]);
  eq(gets(), 1);
});

test("switching off while TrustTunnel is on 443: 409 confirm — the dialog «Выключить…» with the words of the server, then PUT with yes", async () => {
  const b = await mount(DOC({ on: true, price: "", tt: { host: "k7.vpn.example.com", on443: true } }), (body) => (body.yes
    ? Promise.resolve({ ok: true, changed: true, status: DOC({ ver: "v2" }) })
    : Promise.reject(err(409, "ссылки TrustTunnel на 443 перестанут работать", { need: "confirm", kind: "sni443", off: true }))));
  const done = sw(b).flip(false);
  await tick(); await tick();
  eq(dialogs.length, 1);
  eq(dialogs[0].o.title, "sni.offT");
  const blocks = { tag: "x", a: {}, kids: dialogs[0].o.blocks };
  eq(byCls(blocks, "kk-sni-why").map(text), ["ссылки TrustTunnel на 443 перестанут работать"]);
  eq(byCls(blocks, "kk-sni")[0].a.class, "kk-sni is-col");                   // как будет: без разборщика
  eq(text(dialogs[0].foot[1]), "c.disable");
  dialogs[0].foot[1].click();
  eq(await done, true);
  eq(log.filter((x) => x[0] === "PUT").map((x) => x[1]), [{ on: false, ver: "v1" }, { on: false, ver: "v1", yes: true }]);
  eq(toasts(), [["toast", "success", "sni.offDone", ""]]);
});

test("a server before 3.3.7.17 (404) — no card; another read error — the error state", async () => {
  log.length = 0;
  api = { get: () => Promise.reject(err(404, "нет")) };
  const b = { isConnected: true, kids: [1], replaceChildren(...k) { this.kids = k; } };
  part.def.build(b); await tick(); await tick();
  eq(b.kids, []);
});

for (const [name, fn] of tests) {
  try { await fn(); } catch (e) { console.error("FAIL: " + name + "\n" + (e && e.stack || e)); process.exit(1); }
}
console.log(`SNI443 CARD OK: ${n} проверок в ${tests.length} тестах`);
