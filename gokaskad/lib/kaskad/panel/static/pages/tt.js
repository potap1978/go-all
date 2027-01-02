/* Kaskad 3 — TrustTunnel в «Протоколах» (3.3.7.17, шаг В4б): раскрытая строка протокола и блоки окна «Настройки:
   TrustTunnel». Вид — доска Claude Design «Kaskad TrustTunnel и IPv6 r2» (export-2026-11-03-r2, кадры t1, t1-self, t2,
   t2-self; решения координатора — stand/logs/D-3317-tt-r1.md и -r2.md). Часть ядра: K.loadPart("tt") грузит
   pages/tt-i18n-ru.js (+ -en.js) и этот файл; он регистрирует часть через K.part("tt", def). Хуки ядра (app.js, стык
   С-8): ttInfo в строке «Протоколов», блоки в psDraw окна «Настройки», поля h3 / on443 в psBody.

   Данные — GET /api/gw/tt (форма tt.show, договор В4а: installed, enabled, running, port, h3, on443, ports_view,
   cert {mode, pref, domain, fp, until, days_left, kept}, devices, udp shared|closed|none, down, shared443, warnings,
   notes) — ресурс ядра R.tt; секретов в ней нет. Запись — общий PUT /api/gw/inbounds/tt/settings {h3?, on443?}
   (SPEC-TT §6.2; сервер принимает их со стыком С-4 — до С-3 строки TrustTunnel в «Протоколах» нет вовсе).

   Правила вида: графика первой (устройства на связи — точками до текста, схема «443 → разбор по имени → TrustTunnel»
   до переключателя), значки 14 / 16 / 20, имена устройств — только textContent, без шаблонных строк и style-атрибутов.

   API части (чистые функции — тест в node: tests/panel/test_panel_tt.py):
     rows(show)  -> [{k, v, mono, warn, tip, link}] — поля раскрытой строки: Порт, HTTP/3, Сертификат, На 443, UDP
     flags(show) -> [текст] — жёлтая метка у имени строки: warnings сервера (сертификат не принят, снят tt-down…);
                    «UDP закрыт» — полем UDP со значком, не меткой
     sel(show)   -> {h3: {cur, sel}, on443: {cur, sel}} — выбор окна «Настройки» по ответу сервера
     body(sel)   -> {h3?, on443?} — только изменённые поля записи
     info(r, show) -> [Node] — раскрытая строка: предупреждения и заметки сервера, поля rows, «ping не работает»
     lead(devs)  -> [Node] — плашки устройств протокола [{name, on}] (на связи — on), первой строкой раскрытой
     psBlocks(show, st, changed) -> [Node] — HTTP/3, Сертификат, На 443; выбор — в st.tt, changed() — после выбора */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const { el, t, icon, U } = K;
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const arr = (v) => (Array.isArray(v) ? v : []);
  const str = (v) => (v === null || v === undefined ? "" : String(v));
  const DASH = "—";

  // дата сертификата: «16.01.2027» (KaskadLang.date — язык панели); не разобрать — пусто, без «Invalid Date»
  function day(iso) {
    const L = window.KaskadLang;
    if (!iso) return "";
    try { const s = L && L.date ? L.date(iso) : ""; if (s) return s; } catch (e) { /* ниже — запасной */ }
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(str(iso));
    return m ? m[3] + "." + m[2] + "." + m[1] : "";
  }
  // порты «47213/tcp · 47213/udp» из ports_view (без него — port и h3)
  function portsText(s) {
    const pv = arr(s.ports_view).filter((p) => isObj(p) && p.port);
    if (pv.length) return pv.map((p) => str(p.port) + "/" + str(p.proto)).join(" · ");
    if (!s.port) return DASH;
    return s.port + "/tcp" + (s.h3 === false ? "" : " · " + s.port + "/udp");
  }
  function certText(c) {
    if (!isObj(c)) return DASH;
    const until = day(c.until);
    if (c.mode === "self") return until ? t("tt.certSelf", { date: until }) : t("tt.certSelfNo");
    const dom = str(c.domain) || DASH;
    return until ? t("tt.certLe", { domain: dom, date: until }) : t("tt.certDom", { domain: dom });
  }
  // поля раскрытой строки (доска t1): набор одинаков во всех состояниях — колонки не прыгают («На 443» при выключенном
  // «Общем порте 443» не пропадает: видно, где включить; ответ CD на вопрос вида 1)
  function rows(show) {
    const s = isObj(show) ? show : {};
    const out = [{ k: t("ib.port"), v: portsText(s), mono: true },
      { k: t("tt.h3"), v: t(s.h3 === false ? "tt.off" : "tt.on") },
      { k: t("tt.cert"), v: certText(s.cert) }];
    if (s.on443 === true) out.push({ k: t("tt.on443"), v: t("tt.on") });
    else if (s.shared443 === true) out.push({ k: t("tt.on443"), v: t("tt.off") });
    else out.push({ k: t("tt.on443"), v: t("tt.on443Off"), link: t("tt.sniName") });
    if (s.udp === "closed") out.push({ k: t("tt.udp"), v: t("tt.udpMixed"), warn: true, tip: t("tt.udpMixedT") });
    else if (s.udp === "shared") out.push({ k: t("tt.udp"), v: t("tt.udpOn"), tip: t("tt.udpOnT") });
    else out.push({ k: t("tt.udp"), v: t("tt.udpNone") });
    return out;
  }
  // предупреждения строки (значок у имени): только warnings сервера (снят перед откатом, не подошёл новый сертификат).
  // «Общий порт 443» включён — штатно, сервер его сюда не кладёт (REV-3317-TT-V4b №1). «UDP закрыт» — полем UDP со значком
  // и полным текстом в подсказке (доска t1-self): отдельной строкой под описанием он повторялся бы
  function flags(show) {
    const s = isObj(show) ? show : {};
    return arr(s.warnings).map(str).filter(Boolean);
  }
  function sel(show) {
    const s = isObj(show) ? show : {};
    const h3 = s.h3 !== false, on = s.on443 === true;
    return { h3: { cur: h3, sel: h3 }, on443: { cur: on, sel: on } };
  }
  function body(x) {
    const out = {};
    if (!isObj(x)) return out;
    ["h3", "on443"].forEach((f) => { const v = x[f]; if (isObj(v) && typeof v.sel === "boolean" && v.sel !== v.cur) out[f] = v.sel; });
    return out;
  }

  // ── DOM ───────────────────────────────────────────────────────────────────────────────────────────────────────────
  const goSite = () => K.goNav("settings", { tab: "site", focus: "settings.site" });
  const note = (tone, ic, text) => el("div", { class: "gx-pnote" + (tone ? " gx-pnote--" + tone : "") }, icon(ic, 16), el("span", { text }));
  // устройства протокола плашками: точка «на связи» — графика первой, имя — textContent
  function devChips(devs) {
    const list = arr(devs).filter((d) => isObj(d) && d.name);
    if (!list.length) return null;
    const on = list.filter((d) => d.on).length;
    return el("div", { class: "kk-tt-devs", role: "list", "aria-label": t("ib.devOn", { n: K.fmtInt(on), m: K.fmtInt(list.length) }) },
      list.map((d) => el("span", { class: "kk-tt-dev", role: "listitem" }, el("i", { class: "kk-tt-dot" + (d.on ? " is-on" : ""), "aria-hidden": "true" }),
        el("span", { class: "kk-tt-dev__n", text: str(d.name), title: str(d.name) }))));
  }
  // поле со ссылкой («Общий порт 443» → «Домен и сайт»), с предупреждением (UDP закрыт) или с полным текстом сервера в
  // подсказке (UDP общим путём) — узлом; остальное — текстом
  function kvNode(list) {
    return U.kv(list.map((x) => {
      if (x.link) return { k: x.k, node: el("span", { class: "kk-tt-inline" }, el("span", { text: x.v + " " }), U.btn(x.link, "link", goSite)) };
      if (x.warn) return { k: x.k, node: el("span", { class: "kk-tt-inline kk-tt-warn", title: x.tip || null }, icon("triangle-exclamation", 16), el("span", { text: x.v })) };
      if (x.tip) return { k: x.k, node: el("span", { title: x.tip, text: x.v }) };
      return { k: x.k, v: x.v, mono: !!x.mono };
    }), { stack: true });
  }
  // переключатель окна: U.sw помнит своё on — после выбора он заменяется новым (фокус остаётся на нём)
  function swi(title, desc, get, set, o) {
    let cur = null;
    const make = () => U.sw(title, desc, get(), (on) => { set(!!on); const n = make(); cur.replaceWith(n); cur = n; try { n.focus({ preventScroll: true }); } catch (e) { /* нет фокуса */ } }, o);
    cur = make();
    return cur;
  }
  function info(r, show) {
    const s = isObj(show) ? show : null;
    const out = [];
    if (!s || s.installed === false) return out;
    arr(s.warnings).map(str).filter(Boolean).forEach((w) => out.push(note("warning", "triangle-exclamation", w)));
    if (isObj(s.cert) && s.cert.mode === "self") out.push(note("warning", "triangle-exclamation", t("tt.self")));
    const kv = kvNode(rows(s));
    kv.classList.add("kk-tt-kv");
    // подсказка у значения UDP — полный текст сервера (gw_in_tt.udp_on / udp_mixed)
    out.push(kv, note("", "circle-info", t("tt.ping")));
    return out;
  }
  function lead(devs) { const n = devChips(devs); return n ? [n] : []; }

  // ── окно «Настройки: TrustTunnel» (доска t2, t2-self): HTTP/3 · Сертификат половинами, «На 443» во всю ширину ──
  // now — строка у заголовка: ТЕКУЩЕЕ состояние сервера (решение координатора r1 п. 7: шапка — что сейчас, выбранное до
  // «Применить» — переключатель и «Что изменится»; на доске t2 шапка следует за переключателем — отступление в отчёте)
  const blk = (cls, h, now, kids) => el("section", { class: "gx-pblk" + (cls ? " " + cls : "") },
    el("div", { class: "gx-pblk__h" }, el("h3", { class: "gx-pblk__t", text: h }), now ? el("span", { class: "gx-pblk__now", text: now }) : null), kids);
  function psBlocks(show, st, changed) {
    const s = isObj(show) ? show : {};
    st.tt = sel(s);
    const x = st.tt;
    // HTTP/3: две ссылки плашками (основная TCP — всегда, вторая UDP — пока включён), переключатель под ними
    const links = el("div", { class: "kk-tt-links", "aria-hidden": "true" });
    const paintLinks = () => links.replaceChildren(
      el("span", { class: "kk-tt-ln is-on" }, icon("link", 14), el("code", { text: "tt://" }), el("span", { text: t("tt.linkTcp") })),
      el("span", { class: "kk-tt-ln" + (x.h3.sel ? " is-on" : " is-off") }, icon("link", 14), el("code", { text: "tt://" }), el("span", { text: t("tt.linkUdp") })));
    paintLinks();
    const h3 = blk("gx-pblk--half", t("tt.h3"), t(x.h3.cur ? "tt.on" : "tt.off"),
      [links, swi(t("tt.h3"), t("tt.h3D"), () => x.h3.sel, (on) => { x.h3.sel = on; paintLinks(); changed(); }, { last: true })]);
    // сертификат: домен — только чтение (меняется в «Домен и сайт»), без домена — самоподписанный и его отпечаток в ссылке
    const c = isObj(s.cert) ? s.cert : {}, self = c.mode === "self";
    const certKids = [el("div", { class: "kk-tt-cert" }, el("span", { class: "kk-tt-cert__ic" + (self ? " is-self" : "") }, icon(self ? "lock" : "shield-check", 20)),
      el("span", { class: "kk-tt-cert__t" }, el("b", { text: self ? certText(c) : (day(c.until) ? t("tt.leUntil", { date: day(c.until) }) : certText(c)) }),
        self ? el("span", { class: "gx-mono", text: str(isObj(K.R.gw) && isObj(K.R.gw.data) ? K.R.gw.data.host : "") }) : el("span", { text: t("tt.certRo") })))];
    if (self) certKids.push(el("p", { class: "gx-pblk__d", text: t("tt.self") }));
    if (c.kept) certKids.push(note("warning", "triangle-exclamation", str(c.kept)));
    // шапка — коротко («самоподписанный» / домен): дата — в плитке ниже, второй раз её не пишем (детектор DUP, REV-3317-TT-V4b №5)
    const cert = blk("gx-pblk--half", t("tt.cert"), self ? t("tt.certSelfNo") : str(c.domain), certKids);
    // «На 443»: схема первой — 443/tcp → разбор по имени → TrustTunnel; без «Общего порта 443» — недоступно и куда идти
    const na = s.shared443 !== true;
    const mini = el("div", { class: "kk-tt-mini" + (na ? " is-na" : ""), "aria-hidden": "true" },
      el("span", { class: "kk-tt-mini__p", text: "443/tcp" }), el("i", { class: "kk-tt-mini__a" }),
      el("span", { class: "kk-tt-mini__n" }, icon("split", 14), el("span", { text: t("tt.sniNode") })), el("i", { class: "kk-tt-mini__a" }),
      s.host443 ? el("code", { class: "kk-tt-mini__p", text: str(s.host443) }) : null, s.host443 ? el("i", { class: "kk-tt-mini__a" }) : null,
      el("b", { class: "kk-tt-mini__t", text: "TrustTunnel" }));
    const paintMini = () => mini.classList.toggle("is-on", !!x.on443.sel);
    paintMini();
    const host = str(s.host443);
    const sw443 = swi(t("tt.on443Sw"), host ? t("tt.on443D", { host }) : t("tt.on443Dn"), () => x.on443.sel, (on) => { x.on443.sel = on; paintMini(); changed(); }, { last: !na, dis: na });
    const b443 = blk("", t("tt.on443"), t(x.on443.cur ? "tt.on" : "tt.off"), [mini, sw443,
      na ? el("div", { class: "kk-tt-na" }, el("span", { class: "kk-tt-why" }, icon("circle-info", 14), el("span", { text: t("tt.on443Na") })), U.btn(t("tt.on443Go"), "link", goSite)) : null]);
    return [h3, cert, b443];
  }

  K.part("tt", {
    build() { return null; },             // своего раздела нет: строка и окно — у «Протоколов»
    rows, flags, sel, body, info, lead, psBlocks, day, portsText, certText,
    portNote: () => t("tt.portOne")
  });
})();
