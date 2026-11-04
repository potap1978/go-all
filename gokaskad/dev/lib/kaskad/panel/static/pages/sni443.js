/* Kaskad 3.3.7.17 — «Настройки › Домен и сайт › Общий порт 443» (SPEC-TT §5.3, §6.2, шаг С3; Claude Design «TrustTunnel
   и IPv6 r2», кадры t5, t5-on, t5-confirm, t5-na, p-t5 — export-2026-11-03-r2). Часть ядра: K.loadPart("sni443") грузит
   pages/sni443-i18n-ru.js (+ -en.js) и этот файл; он регистрирует часть через K.part(). Хук стыка С-8 — app.js
   siteSniCard: карточка в «Домен и сайт» (с доменом и без него — общий 443 бывает и без домена: Reality, TrustTunnel).

   Что рисует (сверху вниз; правило владельца «сначала графика, потом цифры»):
   - схема «кто на 443»: выключен — «443/tcp → кто держит сейчас» (VLESS · TLS с сайтом за ним, VLESS · Reality, сайт
     (nginx), не занят); включён — «443/tcp → разбор по имени → получатели столбиком» (имена карты, TrustTunnel «не
     включён» пунктиром, «всё прочее»); UDP 443 — своей строкой («Hysteria2 · как сейчас»; UDP разборщик не трогает);
   - переключатель «Общий порт 443»; выключен — цена («Весь трафик на 443 пойдёт через разборщик…»), нельзя — причина
     сервера (site_on_443, no_stream, busy_443, bad_name, no_client_ip, nothing) и переключатель заперт; включён — «Перед
     откатом версии: kaskadctl site shared443 off» с «Скопировать» и строка TrustTunnel со ссылкой на его настройки.
   - включение — окно «Включить общий порт 443?» (схема сверху вниз и цена), только после 409 need: "confirm" сервера,
     затем тот же запрос с yes: true; выключение — без окна (443 возвращается прежнему хозяину), а пока TrustTunnel
     «на 443» — тоже через 409 confirm и окно «Выключить общий порт 443?» со словами сервера (ссылки TT меняются);
   - вкладка на домене: перезапуск xray обрывает ответ своего же запроса — карточка ждёт итог по GET (busy), без
     «Нет связи» (REV-C3 С-1).

   Данные — GET /api/site/shared443 (sni443.status: on, plan {ok, why, text, scheme, routes, default, install}, unit,
   holds, map_ok, snapshot.failed, before_rollback, ver, price, domain, site, udp, tt {host, on443}); запись — PUT
   /api/site/shared443 {on, yes?, ver}: 409 confirm — окно; 409 stale — перечитать; другой отказ — тост со словами
   сервера. Секретов в ответах нет (имена карты — только для владельца). Атрибутов style нет (CSP). */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const { el, t, U, icon } = K;
  const arr = (v) => (Array.isArray(v) ? v : []);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const CMD = "kaskadctl site shared443 off";
  const TO = { tls: "VLESS · TLS", reality: "VLESS · Reality", tt: "TrustTunnel" };
  const S = { doc: null, err: null, loading: false, busy: "", seq: 0, hosts: new Set() };

  // ── чтение ───────────────────────────────────────────────────────────────────────────────────────────────────────
  function reload() {
    const mine = ++S.seq;
    S.loading = true;
    if (!S.doc) paint();
    return K.API.site.shared443().then((d) => {
      if (mine !== S.seq) return false;
      S.doc = isObj(d) && isObj(d.plan) ? d : null;
      S.err = S.doc ? null : new Error(t("err.loadFailed"));
      S.loading = false;
      paint();
      return true;
    }, (e) => {
      if (mine !== S.seq) return false;
      S.loading = false;
      if (e && e.status === 404) { S.doc = null; S.err = null; S.gone = true; } else S.err = e || new Error(t("err.loadFailed"));
      paint();
      return false;
    });
  }

  // ── схема «кто на 443» ────────────────────────────────────────────────────────────────────────────────────────────
  const port = (p) => el("span", { class: "kk-sni__p", text: p });
  const arrow = () => el("i", { class: "kk-sni__a", "aria-hidden": "true" });
  const tile = (b, s, dash) => el("span", { class: "kk-sni__t" + (dash ? " is-dash" : "") }, el("b", { text: b }), s ? el("span", { class: "kk-sni__s" }, s) : null);
  const host = (h, extra) => [h ? el("code", { text: h }) : null, h && extra ? " · " : null, extra || null].filter(Boolean);
  const viaText = (b) => TO[b] || t("sni.closed");
  // кто держит 443/tcp без разборщика (схема узла по плану сервера)
  function owner(d) {
    const sc = d.plan.scheme;
    if (sc === "a") return tile(TO.tls, host(d.domain, d.site ? t("sni.site") : ""));
    if (sc === "b") return tile(TO.reality, null);
    if (sc === "c") return tile(t("sni.nginx"), host(d.domain));
    return tile(t("sni.free"), null, true);
  }
  // получатели за разборщиком: имена карты по порядку, TrustTunnel без «на 443» — пунктиром, затем «всё прочее»
  function fan(d) {
    const rows = arr(d.plan.routes).map((r) => (r[1] === "tls" ? tile(TO.tls, host(r[0], d.site ? t("sni.site") : ""))
      : tile(TO[r[1]] || r[1], host(r[0]))));
    if (isObj(d.tt) && !d.tt.on443) rows.push(tile(TO.tt, host(d.tt.host, t("sni.ttOff")), true));
    rows.push(tile(t("sni.rest"), viaText(d.plan.default)));
    return el("div", { class: "kk-sni__fan" }, rows);
  }
  // on — схема включённого (и окна подтверждения: план того, что будет); col — сверху вниз
  function map(d, on, col) {
    const tcp = on ? el("div", { class: "kk-sni__r is-fan" }, port("443/tcp"), arrow(),
      el("span", { class: "kk-sni__n" }, icon("split", 16), el("span", { text: t("sni.node") })), arrow(), fan(d))
      : el("div", { class: "kk-sni__r" }, port("443/tcp"), arrow(), owner(d));
    const udp = arr(d.udp).map((x) => el("div", { class: "kk-sni__r" }, port("443/udp"), arrow(), tile(String(x), t("sni.now"))));
    return el("div", { class: "kk-sni" + (on ? " is-on" : "") + (col ? " is-col" : ""), role: "img", "aria-label": t("sni.title") }, tcp, udp);
  }

  // ── карточка ─────────────────────────────────────────────────────────────────────────────────────────────────────
  const why = (text, warn) => el("p", { class: "kk-sni-why" + (warn ? " kk-sni-why--warn" : "") }, icon(warn ? "triangle-exclamation" : "circle-info", 14), el("span", { text }));
  const impact = (items) => el("ul", { class: "gx-impact" }, items.map((x) => el("li", { class: "gx-impact__i" },
    el("span", { class: "gx-impact__m" }, icon(x[0], 14)), el("span", { text: x[1] }))));
  function card() {
    const head = (on) => ({ icon: "split", cls: "kk-snic", find: "settings.shared443", acts: on === null ? [] : [U.chip(t(on ? "sni.on" : "sni.off"), on ? "success" : "off")] });
    if (S.gone) return null;                                    // сервер до 3.3.7.17: общего 443 нет
    const d = S.doc;
    if (!d) {
      const body = S.err ? U.state("error", (S.err && S.err.message) || "", () => reload()) : U.skel(2);
      return U.sec(t("sni.title"), t("sni.lead"), [body], head(null));
    }
    const on = d.on === true, can = d.plan.ok === true;
    const kids = [map(d, on, false)];
    const flip = (v) => toggle(v);
    kids.push(U.sw(t("sni.title"), "", on, flip, { dis: !!S.busy || (!on && !can), last: true }));
    if (S.busy) kids.push(el("p", { class: "kk-sni-busy", "aria-live": "polite" }, icon("arrow-rotate-right", 14), el("span", { text: S.busy })));
    if (on) {
      if (d.unit === false) kids.push(why(t("sni.unitDown"), true));
      else if (d.holds === false) kids.push(why(t("sni.notAlone"), true));
      if (!can) kids.push(why(d.plan.text || "", true));
      else if (d.map_ok === false) kids.push(why(t("sni.mapOld"), true));
      kids.push(el("div", { class: "kk-sni-cmd" }, el("span", { text: t("sni.rollback") }), el("code", { text: CMD }),
        U.copyBtn(CMD, t("c.copy"), { kind: "tertiary", md: false })));
      if (isObj(d.tt)) kids.push(el("p", { class: "kk-sni-line" }, el("span", { text: t("sni.ttOn") }), el("span", { class: "kk-sni-line__dot", "aria-hidden": "true", text: "·" }),
        U.btn(t("sni.ttLink"), "link", () => K.goNav("inbounds", { focus: "tt" }))));
    } else if (!can) {
      kids.push(why(d.plan.text || ""));
    } else {
      kids.push(impact([["gauge", t("sni.cost")]]));
      const failed = isObj(d.snapshot) && isObj(d.snapshot.failed) ? d.snapshot.failed.why : "";
      if (failed) kids.push(why(t("sni.failed", { why: String(failed) }), true));
    }
    return U.sec(t("sni.title"), t("sni.lead"), kids, head(on));
  }
  function paint() {
    for (const box of [...S.hosts]) {
      if (!box.isConnected && box._painted) { S.hosts.delete(box); continue; }
      const c = card();
      box.replaceChildren(...(c ? [c] : []));
      box._painted = true;
    }
  }

  // ── запись ───────────────────────────────────────────────────────────────────────────────────────────────────────
  // окно подтверждения -> Promise<bool>. Включение: схема того, что будет (сверху вниз), и цена. Выключение (только
  // когда сервер ответил ценой: TrustTunnel «на 443» — его ссылки меняются, REV-C3 З-2): схема «как без разборщика» и
  // слова сервера
  function confirm(d, on, text) {
    return new Promise((done) => {
      let fin = false;
      const end = (v) => { if (!fin) { fin = true; done(v); } };
      const items = [["gauge", t("sni.cost")]];
      if (arr(d.plan.install).length) items.push(["arrow-down-to-line", t("sni.install", { packages: d.plan.install.join(", ") })]);
      if (d.plan.scheme === "d") items.push(["circle-info", t("sni.dClose")]);
      const blocks = on ? [map(d, true, true), impact(items)] : [map(d, false, true), why(text, true)];
      const dlg = K.openDialog({ stack: true, icon: "split", title: t(on ? "sni.confT" : "sni.offT"), size: "560px", onClose: () => end(false), blocks });
      dlg.box.classList.add("gx-dlg--price");
      dlg.setFoot([U.btn(t("c.cancel"), "tertiary", () => { end(false); dlg.close(); }, { md: true }),
        U.btn(t(on ? "c.enable" : "c.disable"), "primary", () => { end(true); dlg.close(); }, { md: true })]);
    });
  }
  // REV-C3 С-1: вкладка на домене (схема (a): клиент → xray TLS :443 → сайт → панель) — перезапуск xray внутри запроса
  // обрывает его же ответ («Нет связи» над удачным переключением). Это не сбой: ждём итог по состоянию — GET каждые
  // FOLLOW_MS, пока переход держит замок (busy) или сервер не отвечает, до FOLLOW_MAX_MS. Браузер без сети — запрос не
  // ушёл: обычная ошибка (как siteTabGone в app.js)
  const FOLLOW_MS = 2000, FOLLOW_MAX_MS = 60000;
  const cut = (e) => !!e && (e.code === "net" || e.code === "timeout") && typeof K.tabVia === "function" && K.tabVia() === "proxy"
    && !(e.code === "net" && typeof navigator !== "undefined" && navigator && navigator.onLine === false);
  function follow(on) {
    const mine = ++S.seq, until = Date.now() + FOLLOW_MAX_MS;
    const step = () => K.API.site.shared443().then((d) => (isObj(d) && isObj(d.plan) && d.busy !== true ? d : null), () => null).then((d) => {
      if (mine !== S.seq) return false;
      if (d) {
        S.doc = d; S.err = null; S.busy = "";
        paint();
        const failed = isObj(d.snapshot) && isObj(d.snapshot.failed) ? String(d.snapshot.failed.why || "") : "";
        if (d.on === on) K.toast(t(on ? "sni.onDone" : "sni.offDone"), "", "success");
        else if (failed) K.toast(t("sni.title"), t("sni.failed", { why: failed }), "danger");
        K.loadAll(["site", "inbounds"]).catch(() => null);
        return d.on === on;
      }
      if (Date.now() >= until) { S.busy = ""; K.toast(t("sni.title"), t("err.net"), "danger"); reload(); return false; }
      return new Promise((ok) => setTimeout(ok, FOLLOW_MS)).then(step);
    });
    return step();
  }
  function toggle(on) {
    if (S.busy || !S.doc) return Promise.resolve(false);
    const send = (yes) => K.API.site.shared443Set(Object.assign({ on, ver: S.doc.ver }, yes ? { yes: true } : {}));
    const done = (res) => {
      S.busy = "";
      if (isObj(res) && isObj(res.status) && isObj(res.status.plan)) S.doc = res.status;
      if (isObj(res) && res.changed) K.toast(t(on ? "sni.onDone" : "sni.offDone"), "", "success");
      paint();
      if (isObj(res) && res.changed) K.loadAll(["site", "inbounds"]).catch(() => null);      // карта узла: VLESS на сокете или снова на 443
      return true;
    };
    // mut — запрос мог поменять узел (включение с yes, любое выключение): его обрыв на вкладке на домене — ждём итог
    const fail = (mut) => (e) => {
      if (mut && cut(e)) return follow(on);
      S.busy = "";
      const need = e && isObj(e.data) ? e.data.need : "";
      if (need === "stale") { reload(); return false; }
      K.toast(t("sni.title"), (e && e.message) || "", "danger");
      reload();
      return false;
    };
    const run = () => {                                         // тот же запрос с yes — после окна цены
      S.busy = t(on ? "sni.busyOn" : "sni.busyOff");
      paint();
      return send(true).then(done, fail(true));
    };
    // сначала без yes: включение — сервер отвечает ценой (409 confirm); выключение — тоже, пока TrustTunnel «на 443»;
    // окно, затем тот же запрос с yes. Выключение без цены сервер делает сразу
    S.busy = t(on ? "sni.busyOn" : "sni.busyOff");
    paint();
    return send(false).then(done, (e) => {
      if (!(e && e.status === 409 && isObj(e.data) && e.data.need === "confirm")) return fail(!on)(e);
      S.busy = "";
      const d = on && isObj(e.data.plan) ? Object.assign({}, S.doc, { plan: Object.assign({}, S.doc.plan, e.data.plan) }) : S.doc;
      paint();
      return confirm(d, on, String(e.message || "")).then((yes) => (yes ? run() : false));
    });
  }

  // ── регистрация ──────────────────────────────────────────────────────────────────────────────────────────────────
  // build(box) — карточка в «Домен и сайт»: box живёт, пока его держит раздел; каждый показ перечитывает состояние
  K.part("sni443", {
    build(box) {
      S.hosts.add(box);
      paint();
      reload();
    },
    pure: { map, owner, fan, viaText, CMD }
  });
})();
