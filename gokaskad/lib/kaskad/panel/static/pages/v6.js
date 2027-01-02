/* Kaskad 3.3.7.17 V6T V6 — «IPv6 для устройств» (SPEC-V6T §9, §13; Claude Design «TrustTunnel и IPv6» r2 —
   kaskad-tt/export-2026-11-03-r2: ttv-r2/frames-v.js, css/ttv-r2.css → v6.css; решения D-3317-tt-r2 «по r2»). Часть ядра:
   K.loadPart("v6") грузит pages/v6-i18n-ru.js (+ -en.js), этот файл; он регистрирует часть через K.part().

   Что рисует (графика первой — правило владельца):
   - row(host) — строка карточки «Настройки › Шлюз» под «Сетью шлюза» (кадр v1): «Выключено» или «Включено · сеть» и
     «Настроить…»;
   - open() — окно «IPv6 для устройств» (кадр v2, узор окна настроек протокола gx-dlg--pset): схема «устройства → шлюз →
     напрямую / выходы / ключи AmneziaWG» с отметкой «IPv6 есть / нет» у каждого пути, выключатель (включить нельзя — серый
     с причиной, кадр v2-na; выключить запись можно всегда — решение координатора 03.11 п. 5), сеть «Оставить · Новая
     случайная · Своя…», протоколы с отметками (L2TP/PPTP/SSTP — текст сервера ppp, решение r2 п. 5), справа «Что
     изменится» по прогону ?dry=1 (перезапуски — только из changes сервера; xray «hot» — «подхватит без перезапуска»,
     перезапуск — только при «restart», решение 03.11 п. 1; «без обрыва» — одной строкой, решение r2 п. 3);
   - ps(host, kind) — блок «Сеть» окна «Настройки протокола» (кадр v3): «Сеть IPv4», «Сеть IPv6 · следует за IPv4» и
     выключатель «IPv6 у этого протокола»; IPv6 выключен на шлюзе — «Включить…» (это окно); MTU < 1280 — причина;
     L2TP/PPTP/SSTP — текст ppp; у протоколов без сети устройств (VLESS, SOCKS5, Hysteria2) блока нет.

   Данные: GET /api/gw/v6 (v6net.view: on, want, why, prefix, off, avail, direct, kinds {kind: {on, net6, net4, why,
   mtu}}, exits, ver); запись — PUT /api/gw/v6 {on?, prefix?, off?, ver, yes?}, прогон ?dry=1 → {changes, confirm}.
   «Новая случайная» сеть — своя, crypto.getRandomValues (RFC 4193, 40 бит): прогон и запись берут одну и ту же (сервер
   по "new" выбрал бы новую при каждом запросе). Перезапуск в прогоне (confirm) — окно уже показало его, запись идёт с
   yes; 409 need: "confirm" без прогона — окно подтверждения со списком сервера; 409 object_changed — «обновите окно».
   Выключатель протокола (off) пишет сразу через подтверждение со списком «Что изменится» — у окна протокола своя запись
   и свой план, IPv6 протокола — настройка шлюза. Атрибутов style нет (CSP). */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const { el, t, U } = K;
  const readOnly = !!window.KaskadTelegram;
  const arr = (v) => (Array.isArray(v) ? v : []);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const NET = ["wg", "awg1", "awg2", "awg3", "openvpn", "ocserv", "ikev2"];   // свой IPv6 устройств (v6net.KINDS)
  const PPP = ["l2tp", "pptp", "sstp"];                                       // IPv6 мимо сервера, текст ppp (Р-15)
  const KINDS = NET.concat(PPP);
  const FRESH_MS = 15000;                                                     // строка «Шлюза» не спрашивает чаще
  const S = { doc: null, at: 0, err: null, load: null, rows: new Set(), pss: new Set(), dseq: 0 };
  let ppSeq = 0;                                                              // имена групп выбора сети в окнах
  // причины кодами сервера (v6net.REASONS, why_off, avail, direct) → ключи текста; незнакомый код — как есть
  const WHY = { exit_no_v6: "v6.why.exit_no_v6", exit_unknown: "v6.why.exit_unknown", node_no_v6: "v6.why.node_no_v6", leg: "v6.why.leg",
    kind_off: "v6.why.kind_off", ppp: "v6.why.ppp", mtu: "v6.why.mtu", kernel_off: "v6.why.kernel_off", sys_off: "v6.why.sys_off",
    lo_off: "v6.why.lo_off", no_mid: "v6.why.no_mid", restored: "v6.why.restored", bad: "v6.why.bad", gw_off: "v6.why.gw_off" };
  const whyText = (code, p) => (WHY[code] ? t(WHY[code], p) : String(code));
  const title = (k) => (K.inboundTitle ? K.inboundTitle(k) : k);
  const icon = (n, s) => K.icon(n, s);
  const cap = (x) => x.charAt(0).toUpperCase() + x.slice(1);                  // строка списка — с заглавной (текст сервера gw_v6.chg.restart — со строчной)
  const gwOff = () => !!(K.R && K.R.gw && K.R.gw.data && K.R.gw.data.enabled === false);
  const awgKeys = () => (K.R && K.R.exits && K.R.exits.loaded && K.R.exits.data ? arr(K.R.exits.data.rows) : []).some((r) => r.kind === "awg" || r.wg);

  // ── чистые решения (тесты — tests/panel/test_panel_v6.py, в node без DOM) ─────────────────────────────────────────────
  function norm(j) {
    const d = isObj(j) ? j : {};
    const kinds = {};
    if (isObj(d.kinds)) Object.keys(d.kinds).forEach((k) => { const r = d.kinds[k]; if (isObj(r)) kinds[k] = { on: r.on === true, net6: arr(r.net6).map(String), net4: arr(r.net4).map(String), why: r.why ? String(r.why) : "", mtu: r.mtu === undefined ? null : r.mtu }; });
    const av = isObj(d.avail) ? d.avail : {};
    const dir = isObj(d.direct) ? d.direct : {};
    return { on: d.on === true, want: d.want === true, why: d.why ? String(d.why) : "", prefix: String(d.prefix || ""), off: arr(d.off).map(String), sticky: arr(d.sticky).map(String),
      avail: { ok: av.ok !== false, why: av.why ? String(av.why) : "" }, direct: { ok: dir.ok === true, addr6: dir.addr6 ? String(dir.addr6) : "", why: dir.why ? String(dir.why) : "" },
      kinds, exits: arr(d.exits).filter(isObj).map((x) => ({ id: String(x.id || ""), name: String(x.name || x.id || ""), v6: x.v6 === true ? true : x.v6 === false ? false : null, addr6: x.addr6 ? String(x.addr6) : "" })),
      ver: d.ver === undefined ? null : d.ver };
  }
  // почему выключатель серый (кадр v2-na): шлюз выключен, ядро, система, lo, нет machine-id. restored и bad — не серый:
  // их текст — «включите заново», а включают только здесь (CLI и MCP не включают)
  function lockOf(doc, off) {
    if (off) return "gw_off";
    if (!doc.avail.ok) return doc.avail.why || "kernel_off";
    return "";
  }
  function whyOf(doc, off) {
    return lockOf(doc, off) || (doc.why === "restored" || doc.why === "bad" ? doc.why : "");
  }
  // с чего начинает выключатель (решение координатора 03.11 п. 5): работает сейчас — включён; запись включена, но
  // включение заперто (ядро, система, lo, machine-id, шлюз) — тоже включён и доступен: выключить запись можно всегда,
  // серым остаётся только включение. restored и bad — выключен: их совет «включите заново»
  function baseOn(doc, off) {
    return doc.on || (doc.want && !!lockOf(doc, off));
  }
  // одно состояние для строки «Шлюза», подзаголовка окна и блока «Сеть» окна протокола (REV-3317-V6T-V6 З-1): on —
  // работает; broken — запись включена, а IPv6 не работает (why — причина; rec — выключатель окна стоит включённым:
  // ядро, система, lo, machine-id, шлюз — «Включено · не работает»; restored и bad — выключенным: «Не работает»); off
  function stateOf(doc, off) {
    if (doc.on) return { st: "on" };
    if (doc.want) return { st: "broken", why: doc.why || doc.avail.why || lockOf(doc, off), rec: baseOn(doc, off) };
    return { st: "off" };
  }
  function stText(s) {
    if (s.st !== "broken") return t(s.st === "on" ? "v6.on" : "v6.off");
    return t(s.rec ? "v6.broken" : "v6.brokenRec", { why: s.why ? whyText(s.why) : "—" });
  }
  // { b: тело записи | null, empty: «Своя…» без сети } — только то, что поменяли; cur — с чего начал выключатель (baseOn).
  // on — и когда запись расходится с выключателем (restored, bad: запись включена, выключатель — нет): без on сеть
  // записалась бы поверх «включено» (REV-3317-V6T-V6 С-1; сервер сам тоже не включает — v6net._record)
  function body(doc, F, cur) {
    const b = {};
    if (F.on !== (cur === undefined ? doc.on : cur) || F.on !== doc.want) b.on = F.on;
    if (F.pfx === "rnd" && F.rnd) b.prefix = F.rnd;
    if (F.pfx === "own") {
      const v = String(F.own || "").trim();
      if (!v) return { b: null, empty: true };
      b.prefix = v;
    }
    return { b: Object.keys(b).length ? b : null, empty: false };
  }
  // тело записи «Применить»: изменённое + ver чтения; yes — перезапуск уже показан в «Что изменится» этого окна (confirm
  // прогона) или его подтвердили окном 409 need: "confirm". null — записывать нечего
  function reqOf(doc, F, cur, plan, yes) {
    const b = body(doc, F, cur).b;
    if (!b) return null;
    const r = Object.assign({}, b, { ver: doc.ver });
    if (yes || (isObj(plan) && arr(plan.confirm).length)) r.yes = true;
    return r;
  }
  // разбор отказа записи (REV-3317-V6T-V6 З-4, З-5): auth — вход (панель сама); confirm — 409 need: "confirm" без yes —
  // окно подтверждения со списком сервера; changed — 409 object_changed, «обновите окно»; lost — срок или обрыв: запись
  // могла пройти — перечитать; text — причина словами сервера
  function errOf(e, yes) {
    if (!e || e.status === 401) return { k: "auth" };
    if (e.status === 409 && isObj(e.data) && e.data.need === "confirm" && !yes) return { k: "confirm", list: arr(e.data.consequences).map(String) };
    if (e.code === "object_changed") return { k: "changed" };
    if (e.code === "timeout" || e.code === "net") return { k: "lost" };
    return { k: "text" };
  }
  // что показывает «Что изменится» (REV-3317-V6T-V6 З-2): hint — «Своя…» без сети (подсказка, кнопка недоступна); none —
  // менять нечего; err — отказ прогона; wait — прогон идёт; list — строки items()
  function chgView(b, plan, err, L) {
    if (b.empty) return "hint";
    if (!b.b) return "none";
    if (err) return "err";
    if (!plan) return "wait";
    return L.length ? "list" : "none";
  }
  // сеть /48 внутри fd00::/8 из 5 случайных байт: fdXX:XXXX:XXXX::/48, запись IPv6 без ведущих нулей и с «::»
  function randPrefix(bytes) {
    const b = bytes || crypto.getRandomValues(new Uint8Array(5));
    const g = [0xfd00 | b[0], (b[1] << 8) | b[2], (b[3] << 8) | b[4], 0, 0, 0, 0, 0];
    let best = [-1, 0];
    for (let i = 0; i < 8;) {
      if (g[i]) { i += 1; continue; }
      let j = i;
      while (j < 8 && !g[j]) j += 1;
      if (j - i > best[1]) best = [i, j - i];
      i = j;
    }
    const hx = (a) => a.map((x) => x.toString(16)).join(":");
    return (best[1] >= 2 ? hx(g.slice(0, best[0])) + "::" + hx(g.slice(best[0] + best[1])) : hx(g)) + "/48";
  }
  // пути схемы: [{n, ok, s, more?}] — напрямую, выходы xray (v6: true — есть, false — нет, null — не проверен), ключи AmneziaWG
  function paths(doc, awg, max) {
    const out = [{ n: t("v6.direct"), ok: doc.direct.ok, s: doc.direct.ok ? t("v6.directYes", { addr: doc.direct.addr6 }) : whyText(doc.direct.why || "node_no_v6") }];
    const ex = doc.exits, lim = max || 6;
    ex.slice(0, ex.length > lim ? lim - 1 : lim).forEach((x) => out.push({ n: x.name, ok: x.v6 === true, s: x.v6 === true ? "" : whyText(x.v6 === false ? "exit_no_v6" : "exit_unknown", { name: x.name }) }));
    if (ex.length > lim) out.push({ n: t("v6.more", { n: ex.length - lim + 1 }), ok: null, s: "", more: true });
    if (awg) out.push({ n: t("v6.awg"), ok: false, s: whyText("leg") });
    return out;
  }
  // протоколы окна: [{kinds, name, net, ok, text, warn?, ppp?}] — после «Применить» (F.on); kind_off — «у протокола выключен»
  function protos(doc, on) {
    const rows = [];
    NET.forEach((k) => {
      const r = doc.kinds[k];
      if (!r) return;
      const base = { kinds: [k], name: title(k), net: r.net6.join(", ") };
      if (r.why === "mtu") rows.push(Object.assign(base, { ok: false, warn: true, text: whyText("mtu", { mtu: r.mtu }) }));
      else if (doc.off.indexOf(k) >= 0) rows.push(Object.assign(base, { ok: false, text: whyText("kind_off") }));
      else if (!on) rows.push(Object.assign(base, { ok: false, text: t("v6.no") }));
      else rows.push(Object.assign(base, { ok: true, text: r.on ? t("v6.yes") : t("v6.will") }));
    });
    const ppp = PPP.filter((k) => doc.kinds[k]);
    if (ppp.length) rows.push({ kinds: ppp, name: ppp.map(title).join(", "), net: "", ok: false, ppp: true, text: whyText("ppp") });
    return rows;
  }
  // «Что изменится» по changes прогона: [{ico, tone?, text, chips?}]. offAfter — исключения после записи: «без обрыва»
  // делится на «IPv6 появится» и «IPv6 закроется». recOff — запись выключает IPv6, который и так не работает (ядро,
  // система…): changes у сервера пустые, а «менять нечего» было бы неправдой
  function items(ch, doc, offAfter, recOff) {
    if (!isObj(ch)) return [];
    const before = arr(ch.on)[0] === true, after = arr(ch.on)[1] === true;
    const off = arr(offAfter || doc.off);
    const L = [];
    if (recOff) L.push({ ico: "circle-info", tone: "soft", text: t("v6.recOff") });
    const pf = arr(ch.prefix).map(String);                          // смена сети — тоже изменение (З-2)
    if (pf.length === 2 && pf[0] !== pf[1]) L.push({ ico: "arrow-right-arrow-left", text: t("v6.netChg", { from: pf[0], to: pf[1] }) });
    const restart = arr(ch.restart).map(String);
    // «один раз, при первом включении» — только пока OpenVPN IPv6 не выдавал (sticky): потом его перезапуск — смена
    // сети, обычной строкой (З-3; сервер — v6net.changes, OpenVPN v6_server)
    const first = arr(doc.sticky).indexOf("openvpn") < 0;
    restart.forEach((k) => L.push({ ico: "arrow-rotate-right", text: k === "openvpn" && first ? t("v6.rsOvpn") : t("v6.restart", { what: title(k) }) }));
    // xray шлюза (решение координатора 03.11 п. 1): «hot» — двойники tproxy6 горячим путём, без перезапуска; строка
    // перезапуска — только при «restart»
    if (ch.xray === "restart") L.push({ ico: "arrow-rotate-right", text: t("v6.rsXray") });
    else if (ch.xray === "hot") L.push({ ico: "circle-info", tone: "soft", text: t(after ? "v6.hotXray" : "v6.hotXrayOff") });
    const calm = KINDS.filter((k) => restart.indexOf(k) < 0 && (arr(ch.live).indexOf(k) >= 0 || arr(ch.reload).indexOf(k) >= 0));
    const opens = calm.filter((k) => after && off.indexOf(k) < 0), closes = calm.filter((k) => opens.indexOf(k) < 0);
    if (opens.length) L.push({ ico: "circle-info", tone: "soft", text: t("v6.noDrop", { what: opens.map(title).join(", ") }) });
    if (closes.length) L.push({ ico: "circle-info", tone: "soft", text: t("v6.noDropOff", { what: closes.map(title).join(", ") }) });
    const soft = isObj(ch.soft) ? KINDS.filter((k) => Number(ch.soft[k]) > 0) : [];
    if (soft.length) L.push({ ico: "key", tone: "soft", text: t("v6.soft"), chips: soft.map((k) => title(k) + " · " + Number(ch.soft[k])) });
    if (after && !before) {
      const no = doc.exits.filter((x) => x.v6 === false).map((x) => x.name);
      if (no.length) L.push({ ico: "circle-info", tone: "soft", text: t("v6.exitNo", { exit: no.join("», «") }) });
    }
    return L;
  }
  // блок «Сеть» окна протокола (кадр v3): null — блока нет (не протокол сети устройств или его нет в ответе)
  function psRow(doc, kind) {
    if (KINDS.indexOf(kind) < 0 || !doc || !doc.kinds[kind]) return null;
    const r = doc.kinds[kind];
    if (PPP.indexOf(kind) >= 0 || r.why === "ppp") return { mode: "ppp", net4: r.net4 };
    if (r.why === "mtu") return { mode: "mtu", net4: r.net4, mtu: r.mtu };
    if (!doc.on && doc.want) return { mode: "broken", net4: r.net4, state: stateOf(doc, gwOff()) };   // З-1: не «выключен»
    if (!doc.on) return { mode: "gwoff", net4: r.net4 };
    return { mode: "net", net4: r.net4, net6: r.net6, on: doc.off.indexOf(kind) < 0 };
  }
  const offWith = (doc, kind, on) => KINDS.filter((k) => (k === kind ? !on : doc.off.indexOf(k) >= 0));

  // ── данные ─────────────────────────────────────────────────────────────────────────────────────────────────────────
  function ensure(force) {
    if (S.load) return S.load;
    // ошибка чтения — тоже на FRESH_MS: перерисовка карточки «Шлюз» не шлёт GET каждый раз (П-3; view запускает команды)
    if (!force && (S.doc || S.err) && Date.now() - S.at < FRESH_MS) return Promise.resolve(S.doc);
    const p = K.API.gw.v6().then((j) => { S.doc = norm(j); S.at = Date.now(); S.err = null; return S.doc; }, (e) => { S.err = e; S.at = Date.now(); return S.doc; });
    S.load = p.then((d) => { S.load = null; paintAll(); return d; });
    return S.load;
  }
  function paintAll() {
    S.rows.forEach((h) => { if (h.isConnected) paintRow(h); else S.rows.delete(h); });
    S.pss.forEach((h) => { if (h.isConnected) paintPs(h); else S.pss.delete(h); });
  }
  function afterWrite(res) {
    const warns = arr(res && res.warnings).filter((x) => typeof x === "string");
    K.toast(String((res && res.text) || t("v6.title")), warns.join(" "), warns.length ? "warning" : "success");
    S.at = 0;
    ensure(true);
    K.loadAll(["gw", "inbounds", "reissue"]).catch(() => null);     // пометки «выдать заново» и строки протоколов
  }

  // ── узлы ───────────────────────────────────────────────────────────────────────────────────────────────────────────
  const sec = (cls, h, now, kids, nowCls) => el("section", { class: "gx-pblk" + (cls ? " " + cls : "") },
    el("div", { class: "gx-pblk__h" }, el("h3", { class: "gx-pblk__t", text: h }), now || nowCls ? el("span", { class: "gx-pblk__now" + (nowCls ? " " + nowCls : ""), text: now || "" }) : null), kids);
  const mk = (ok, text) => el("span", { class: "kk-v6-mk kk-v6-mk--" + (ok ? "ok" : "no") }, icon(ok ? "check" : "xmark", 14), el("span", { text }));
  const why = (ic, text, warn) => el("p", { class: "kk-v6-why" + (warn ? " kk-v6-why--warn" : "") }, icon(ic, 14), el("span", { text }));
  // выключатель — разметка U.sw (gx-sw), но с живым состоянием: щелчок не пересоздаёт кнопку (фокус остаётся)
  function toggle(label, desc, on, flip, dis) {
    const b = el("button", { type: "button", class: "gx-sw gx-sw--last", role: "switch", "aria-checked": String(!!on), disabled: dis ? true : null },
      el("span", { class: "gx-sw__t" }, el("span", { text: label }), desc ? el("span", { text: desc }) : null), el("span", { class: "gx-track" }));
    if (flip && !dis) b.addEventListener("click", () => flip(b.getAttribute("aria-checked") !== "true"));
    return b;
  }

  // строка карточки «Шлюз» (кадр v1)
  function row(host) {
    host.classList.add("kk-gw2__net", "kk-v6-row");
    host.hidden = false;
    S.rows.add(host);
    paintRow(host);
    ensure(false);
  }
  function paintRow(host) {
    const d = S.doc;
    const s = d ? stateOf(d, gwOff()) : null;
    const vals = !d ? [el("span", { class: "kk-v6-st", text: S.err ? t("v6.loadFail") : t("c.loading") })]
      : s.st === "on" ? [el("span", { class: "kk-v6-st is-on", text: t("v6.on") }), el("span", { class: "kk-gw2__nv", text: d.prefix })]
        : [el("span", { class: "kk-v6-st" + (s.st === "broken" ? " is-bad" : ""), text: stText(s) })];
    const action = readOnly ? el("span", { class: "gx-hint", "data-find": "settings.gwV6", text: t("tg.v6Web") })
      : U.btn(t("v6.btn"), "tertiary", () => open(), { find: "settings.gwV6" });
    host.replaceChildren(el("span", { text: t("v6.title") }), el("span", {}, vals, action));
  }

  // окно «IPv6 для устройств» (кадр v2)
  function open() {
    if (readOnly) return K.toast(t("tg.v6Web"), "", "info");
    const d = K.openDialog({ size: "1200px", icon: "globe", title: t("v6.title"), sub: t("c.loading"), blocks: [U.skel(3)] });
    d.box.classList.add("gx-dlg--pset");
    d.box.setAttribute("data-v6-dlg", "");                          // метка окна для снимков и детектора
    const my = ++S.dseq;
    const alive = () => d.el.isConnected && my === S.dseq;
    const load = () => Promise.all([K.API.gw.v6(), K.loadAll(["exits", "gw"]).catch(() => null)]).then(([j]) => {
      S.doc = norm(j); S.at = Date.now(); S.err = null;
      paintAll();
      if (alive()) draw(d, S.doc, () => { d.body.replaceChildren(U.skel(3)); load(); });
    }, (e) => {
      if (!alive()) return;
      d.body.replaceChildren(U.al("danger", t("v6.loadFail"), (e && e.message) || t("err.unknown"), { btns: [U.btn(t("c.retry"), "tertiary", load, { icon: "arrow-rotate-right" })] }));
      d.setFoot([U.btn(t("c.close"), "tertiary", () => d.close(), { md: true })]);
    });
    load();
    return d;
  }

  function draw(d, doc, reload) {
    const off = gwOff();
    const lock = lockOf(doc, off), reason = whyOf(doc, off), cur = baseOn(doc, off);
    const F = { on: cur, pfx: "keep", rnd: "", own: "" };
    const st = { plan: null, err: "", errCode: "", lock: false, seq: 0, timer: 0, busy: false, asking: false };
    const sb = d.box.querySelector(".gx-sheet__sub");
    const lc1 = (x) => x.charAt(0).toLowerCase() + x.slice(1);                 // «включено · не работает: IPv6 …»
    if (sb) sb.textContent = t("v6.sub", { net: doc.prefix, st: lc1(stText(stateOf(doc, off))) });

    // схема путей — первой
    const P = paths(doc, awgKeys());
    // пути — списком (П-2): диктор читает отметку и причину каждого пути, а не одну подпись картинки
    const map = el("div", { class: "kk-v6-map" },
      el("div", { class: "kk-v6-map__src" }, el("span", { class: "kk-v6-map__n" }, icon("persons", 16), el("span", { text: t("v6.dev") })), el("i", { class: "kk-v6-map__a" }),
        el("span", { class: "kk-v6-map__n" }, icon("split", 16), el("span", { text: t("v6.gw") }))),
      el("div", { class: "kk-v6-map__paths", role: "list", "aria-label": t("v6.paths") }, P.map((p) => el("div", { class: "kk-v6-map__r" + (p.more ? " is-more" : p.ok ? " is-ok" : " is-no"), role: "listitem" },
        el("span", { class: "kk-v6-map__pn", text: p.n }), p.more ? el("span") : mk(p.ok, p.ok ? t("v6.yes") : t("v6.noClosed")), el("span", { class: "kk-v6-map__s", text: p.s })))));
    const mapBlk = sec("", t("v6.paths"), "", [map]);

    // выключатель
    const swDis = !!lock && !cur;                                                                   // серое — только включение
    const sw = toggle(t("v6.title"), t("v6.desc"), F.on, (v) => { if (st.busy) return; F.on = v; changed(); }, swDis);
    const swBlk = sec("gx-pblk--half", t("v6.title"), "", [sw, reason ? why("circle-info", whyText(reason)) : null], "kk-v6-pend");
    const pend = swBlk.querySelector(".gx-pblk__now");

    // сеть: Оставить · Новая случайная · Своя…
    const name = "v6pp-" + (++ppSeq);
    const ownIn = U.input({ mono: true, max: 64, ph: t("v6.ownPh"), aria: t("v6.own") });
    ownIn.classList.add("kb2-pp__in");
    const rows = {};
    const rad = el("div", { class: "kb2-pp kk-v6-pp", role: "radiogroup", "aria-label": t("v6.netT") });
    const opt = (key, lab, hint, extra) => {
      const id = name + "-" + key;
      const radio = el("input", { type: "radio", name, id, value: key, class: "kb2-pp__rad", "aria-describedby": id + "-s" });
      radio.addEventListener("change", () => { if (radio.checked) pick(key); });
      const c = el("code"), chip = key === "keep" ? el("span", { class: "gx-chip gx-chip--tag gx-chip--tiny", text: t("ps.now") }) : null;
      const s = el("span", { class: "kb2-pp__s", id: id + "-s", text: hint });
      const n = el("div", { class: "kb2-pp__r" + (key === "own" ? " kb2-pp__r--own" : "") }, radio, el("label", { class: "kb2-pp__b", for: id }, el("b", {}, el("span", { text: lab }), c, chip), s), extra || null);
      n.addEventListener("click", (e) => { if (e.target.closest && e.target.closest("button, label, input")) return; pick(key); });
      rows[key] = { n, radio, c, s };
      rad.append(n);
    };
    opt("keep", t("v6.keep"), "");
    const rndBtn = U.btn("", "ghost", () => { if (st.busy) return; F.rnd = randPrefix(); pick("rnd"); }, { icon: "arrow-rotate-right", tip: t("v6.rnd") });
    opt("rnd", t("v6.rnd"), "", rndBtn);
    opt("own", t("v6.own"), t("v6.why.prefix_bad"), ownIn);
    ownIn.addEventListener("focus", () => { if (F.pfx !== "own") pick("own"); });
    ownIn.addEventListener("input", () => { F.own = ownIn.value; if (F.pfx !== "own") pick("own"); else changed(); });
    function pick(key) {
      if (st.busy) return;                                          // запись идёт — окно заперто (З-4)
      if (key === "rnd" && !F.rnd) F.rnd = randPrefix();
      F.pfx = key;
      changed();
    }
    const netBlk = sec("gx-pblk--half", t("v6.netT"), doc.prefix, [rad]);

    // протоколы
    const prBox = el("div", { class: "kk-v6-pr" });
    const prBlk = Object.keys(doc.kinds).length ? sec("", t("v6.protos"), "", [prBox]) : null;

    // «Что изменится»
    const chgN = el("span", { class: "gx-badge gx-badge--accent", hidden: true });
    const chgBody = el("div", { class: "gx-chg__b" });
    const chg = el("aside", { class: "gx-chg kk-v6-chg", "aria-live": "polite", "aria-label": t("ps.chg") }, el("div", { class: "gx-chg__h" }, el("span", { text: t("ps.chg") }), chgN), chgBody);
    const drawChg = () => {
      const b = body(doc, F, cur);
      const L = b.b && st.plan ? items(st.plan.changes, doc, null, b.b.on === false && !doc.on) : [];
      const v = chgView(b, st.plan, st.err, L);
      chgN.hidden = !L.length; chgN.textContent = String(L.length);
      if (v === "hint") { chgBody.replaceChildren(el("p", { class: "gx-chg__empty", text: t("v6.ownNeed") })); return; }
      if (v === "none") { chgBody.replaceChildren(el("p", { class: "gx-chg__empty", text: t("ps.nothing", { title: t("v6.title") }) })); return; }
      if (v === "err") { chgBody.replaceChildren(el("p", { class: "gx-chg__empty", text: st.err })); return; }
      if (v === "wait") { chgBody.replaceChildren(U.skel(2)); return; }
      chgBody.replaceChildren(el("ul", { class: "gx-impact" }, L.map((x) => el("li", { class: "gx-impact__i" + (x.tone ? " gx-impact__i--" + x.tone : "") },
        el("span", { class: "gx-impact__m" }, icon(x.ico, 14)),
        el("span", {}, el("span", { text: cap(x.text) }), x.chips ? el("span", { class: "kk-v6-waits" }, x.chips.map((c) => el("span", { class: "gx-chip gx-wait gx-wait--soft gx-chip--tiny" }, icon("key", 14), el("span", { class: "gx-wait__t", text: c })))) : null)))));
    };
    const askPlan = () => {
      clearTimeout(st.timer);
      st.plan = null; st.err = ""; st.errCode = "";
      const b = body(doc, F, cur);
      if (!b.b) { drawChg(); return; }
      const q = ++st.seq;
      st.timer = setTimeout(() => K.API.gw.v6Put(b.b, true).then((res) => {
        if (q !== st.seq || !d.el.isConnected) return;
        st.plan = isObj(res) ? res : { changes: {} }; drawChg(); paint(); foot();
      }, (e) => {
        if (q !== st.seq || !d.el.isConnected || (e && e.status === 401)) return;
        st.err = (e && e.message) || t("err.unknown"); st.errCode = String((e && isObj(e.data) && e.data.reason) || (e && e.code) || "");
        drawChg(); paint(); foot();
      }), 250);
      drawChg();
    };

    function paint() {
      // запись идёт (до минут: шаги, перезапуски) — выключатель, варианты сети и поле заперты (З-4)
      sw.disabled = st.busy || swDis;
      rndBtn.disabled = st.busy;
      ownIn.disabled = st.busy;
      Object.keys(rows).forEach((k) => { rows[k].radio.disabled = st.busy; });
      sw.setAttribute("aria-checked", String(F.on));
      pend.textContent = F.on === cur ? "" : t(F.on ? "v6.pend" : "v6.pendOff");
      Object.keys(rows).forEach((k) => { rows[k].n.classList.toggle("is-sel", F.pfx === k); rows[k].radio.checked = F.pfx === k; });
      rows.keep.c.textContent = doc.prefix;
      rows.rnd.c.textContent = F.rnd; rows.rnd.c.hidden = !F.rnd || F.pfx !== "rnd";
      rows.own.c.hidden = true;
      const pbad = /^prefix_/.test(st.errCode);
      rows.own.n.classList.toggle("is-bad", F.pfx === "own" && pbad);
      rows.rnd.n.classList.toggle("is-bad", F.pfx === "rnd" && pbad);
      ownIn.setAttribute("aria-invalid", F.pfx === "own" && pbad ? "true" : "false");
      // запись включена, а включение заперто (ядро…) — у протоколов «IPv6 нет», не «будет»
      prBox.replaceChildren(...protos(doc, F.on && (doc.on || !lock)).map((r) => el("div", { class: "kk-v6-pr__r" + (r.ppp ? " is-ppp" : "") },
        el("b", { text: r.name }), el("code", { text: r.net || "—" }),
        r.ppp ? el("span", { class: "kk-v6-pr__w" }, icon("circle-info", 14), el("span", { text: r.text }))
          : r.warn ? el("span", { class: "kk-v6-pr__w is-warn" }, icon("triangle-exclamation", 14), el("span", { text: r.text })) : mk(r.ok, r.text))));
    }

    const errBox = el("div", { class: "gx-pset__err", role: "alert", hidden: true });
    const showErr = (text, btn) => { errBox.replaceChildren(...[el("span", {}, icon("circle-exclamation", 14), document.createTextNode(text)), btn].filter(Boolean)); errBox.hidden = false; };
    function foot() {
      const b = body(doc, F, cur);
      const dis = !b.b || !st.plan || !!st.err || st.lock || st.busy;
      const ok = U.btn(t("c.apply"), "primary", () => apply(), { md: true, dis });
      if (st.busy) ok.setAttribute("aria-busy", "true");
      d.setFoot([errBox, U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true, cls: "gx-pset__cancel", dis: st.busy }), ok]);
      d.foot.classList.add("gx-pset__foot");
    }
    function changed() { if (st.busy) return; errBox.hidden = true; st.lock = false; paint(); askPlan(); foot(); }

    // запись идёт: крестик, Esc и щелчок мимо окна — с вопросом; закрыли — запись продолжается, итог и отказ придут
    // уведомлением (З-4). Ловим раньше обработчиков окна: на window, в фазе захвата, только пока идёт запись
    const guard = (ev) => {
      if (!st.busy || st.asking || !d.el.isConnected) return;
      const tg = ev.target;
      const hit = ev.type === "keydown" ? ev.key === "Escape"
        : tg === d.el || !!(tg && tg.closest && d.box.contains(tg) && tg.closest(".gx-close"));
      if (!hit) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (ev.type === "mousedown") return;                          // щелчок мимо окна — вопрос по click
      st.asking = true;
      K.confirmDialog({ title: t("v6.busyT"), text: t("v6.busyQ"), okLabel: t("c.close"), icon: "circle-info" }).then((go) => {
        st.asking = false;
        if (go && st.busy) d.close();
      });
    };
    const GUARD = ["mousedown", "click", "keydown"];
    const busy = (on) => {
      st.busy = on;
      GUARD.forEach((n) => (on ? window.addEventListener(n, guard, true) : window.removeEventListener(n, guard, true)));
      if (d.el.isConnected) { paint(); foot(); }
    };

    async function apply(yes) {
      const req = reqOf(doc, F, cur, st.plan, yes);
      if (!req || st.lock || st.busy) return;
      errBox.hidden = true;
      busy(true);
      let res;
      try {
        res = await K.API.gw.v6Put(req);
      } catch (e) {
        busy(false);
        const k = errOf(e, req.yes).k;
        if (k === "auth") return;
        if (k === "lost") { S.at = 0; ensure(true); K.loadAll(["gw"]).catch(() => null); }   // запись могла пройти
        if (!d.el.isConnected) {                                    // окно закрыли во время записи — итог тостом
          if (k !== "lost") { S.at = 0; ensure(true); }
          K.toast(k === "changed" ? t("ps.changedElse") : (e && e.message) || t("err.unknown"), "", k === "changed" || k === "confirm" ? "warning" : "danger");
          return;
        }
        if (k === "confirm") {
          const go = await K.confirmDialog({ title: t("v6.title"), text: e.message || "", list: errOf(e, req.yes).list, okLabel: t("c.apply"), icon: "triangle-exclamation", tone: "warning" });
          if (go && d.el.isConnected) apply(true);
          return;
        }
        if (k === "changed") { st.lock = true; showErr(t("ps.changedElse"), U.btn(t("ps.reload"), "tertiary", reload)); foot(); return; }
        showErr(e.message || t("err.unknown"));
        foot();
        return;
      }
      busy(false);
      d.close();
      afterWrite(res);
    }

    d.body.replaceChildren(el("div", { class: "gx-pset" }, el("div", { class: "gx-pset__main" }, mapBlk, swBlk, netBlk, prBlk), chg));
    paint();
    drawChg();
    foot();
  }
  // блок «Сеть» окна «Настройки протокола» (кадр v3); host — section ядра, скрыт, пока блока нет. net (3.3.7.18 Г) — поле
  // сети IPv4 окна (app.js): встаёт под строкой «Сеть IPv4», его запасной блок (net._home) прячется; блока нет — поле
  // возвращается в запасной блок
  function ps(host, kind, net) {
    if (KINDS.indexOf(kind) < 0) { host.hidden = true; return; }
    if (net) host._kkNet = net;
    host.setAttribute("data-v6-kind", kind);
    S.pss.add(host);
    paintPs(host);
    ensure(true);                                                   // окно протокола — состояние сейчас, не из кэша строки
  }
  function paintPs(host) {
    const kind = host.getAttribute("data-v6-kind");
    const r = S.doc ? psRow(S.doc, kind) : null;
    const net = host._kkNet || null;
    if (!r) {
      host.hidden = true; host.replaceChildren();
      if (net && net._home) { net._home.append(net); net._home.hidden = false; }
      return;
    }
    if (net && net._home) net._home.hidden = true;
    host.hidden = false;
    host.className = "gx-pblk kk-v6-ps";
    const kv = (k, v, s, cls) => el("div", { class: "kk-v6-netr__r" }, el("span", { class: "kk-v6-netr__k", text: k }), el("code", { text: v }), el("span", { class: "kk-v6-netr__s" + (cls ? " " + cls : ""), text: s || "" }));
    const lines = [kv(t("v6.ps.net4"), r.net4.join(", ") || "—", "")];
    let tail = null, sw = null;
    if (r.mode === "net") {
      lines.push(kv(t("v6.ps.net6"), r.net6.join(", ") || "—", t("v6.ps.follow")));
      sw = toggle(t("v6.ps.sw"), readOnly ? t("tg.v6Web") : "", r.on, (v) => psFlip(sw, kind, v), readOnly);
    }
    if (r.mode === "gwoff") lines.push(el("div", { class: "kk-v6-netr__r" }, el("span", { class: "kk-v6-netr__k", text: t("v6.ps.net6") }),
      el("span", { class: "kk-v6-off", text: t("v6.ps.gwOff") }), el("span", { class: "kk-v6-netr__s" }, readOnly ? t("tg.v6Web") : U.btn(t("v6.ps.gwOn"), "link", () => open()))));
    if (r.mode === "broken") lines.push(el("div", { class: "kk-v6-netr__r" }, el("span", { class: "kk-v6-netr__k", text: t("v6.ps.net6") }),
      el("span", { class: "kk-v6-off is-bad", text: stText(r.state) }), el("span", { class: "kk-v6-netr__s" }, readOnly ? t("tg.v6Web") : U.btn(t("v6.btn"), "link", () => open()))));
    if (r.mode === "mtu") tail = why("triangle-exclamation", whyText("mtu", { mtu: r.mtu }), true);
    if (r.mode === "ppp") tail = why("circle-info", whyText("ppp"));
    host.replaceChildren(...[el("div", { class: "gx-pblk__h" }, el("h3", { class: "gx-pblk__t", text: t("v6.ps.netT") }), el("span", { class: "gx-pblk__now", text: r.net4.join(", ") })),
      el("div", { class: "kk-v6-netr" }, lines.slice(0, 1)), net, lines.length > 1 ? el("div", { class: "kk-v6-netr" }, lines.slice(1)) : null, tail, sw].filter(Boolean));
  }
  // «IPv6 у этого протокола»: прогон с новым списком исключений → подтверждение со списком «Что изменится» → запись
  async function psFlip(btn, kind, on) {
    const doc = S.doc;
    if (!doc || btn.getAttribute("aria-busy") === "true") return;
    const list = offWith(doc, kind, on);
    const busy = (v) => { btn.disabled = v; if (v) btn.setAttribute("aria-busy", "true"); else btn.removeAttribute("aria-busy"); };
    busy(true);
    try {
      const dry = await K.API.gw.v6Put({ off: list }, true);
      const L = items(isObj(dry) ? dry.changes : null, doc, list).map((x) => cap(x.text) + (x.chips ? ": " + x.chips.join(", ") : ""));
      const go = await K.confirmDialog({ title: t(on ? "v6.ps.onT" : "v6.ps.offT", { title: title(kind) }), text: L.length ? t("ps.chg") : t("ps.nothing", { title: title(kind) }),
        list: L, okLabel: t("c.apply"), icon: "globe" });
      if (!go) { busy(false); return; }
      const req = { off: list, ver: doc.ver };
      if (arr(dry && dry.confirm).length) req.yes = true;
      const res = await K.API.gw.v6Put(req);
      busy(false);
      afterWrite(res);
    } catch (e) {
      busy(false);
      if (!e || e.status === 401) return;
      if (e.code === "object_changed") { S.at = 0; ensure(true); K.toast(t("ps.changedElse"), "", "warning"); return; }
      K.toast(e.message || t("err.unknown"), "", "danger");
    }
  }

  K.part("v6", {
    build: (box) => row(box), row, ps, open,
    pure: { norm, lockOf, whyOf, baseOn, stateOf, stText, body, reqOf, errOf, chgView, randPrefix, paths, protos, items, psRow, offWith, KINDS },
    io: { ensure, S },                                              // тесты: повтор GET после ошибки (П-3)
  });
})();
