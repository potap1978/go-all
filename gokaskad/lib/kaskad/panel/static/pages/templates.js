/* Kaskad 3 — часть «Пользователи › Шаблоны» (3.3.7.16, полоса В; Claude Design «Kaskad Уровни и шаблоны» r2, кадры
   Т1–Т3, В1 (·РФ, ·нет), Р1, Р2, телефон; HANDOFF-levels.md §1–§8; договор k3/handoff/briefs/CONTRACT-3316-cfg.md §3,
   §4, §7). K.loadPart("templates") грузит pages/templates-i18n-ru.js (+ -en.js), затем этот файл (K.part).
   Список (#people?tab=templates): свои — полоса «кому выдан» первой (группы · пользователи · устройства), имя, разделы,
   «выдан: …», «Выдать» и «⋯»; встроенные — отдельным списком без полосы: связью не выдаются, только копией («Выдать» —
   копия и выдача, «Сделать свой» — копия). Своих нет — пояснение и встроенные карточками. Редактор (#people?tab=
   templates&focus=t-…): разделы «Путь трафика» и «Подписка» строками, у каждого «в шаблоне / нет»; правка — полоса
   изменений, «Сохранить» — окно «Что изменится» (?dry=1). Подписку правит редактор рецепта полосы Б (часть
   «sub-recipe»: editor(host, {recipe, level: "template", onChange})); пока его нет — строки рецепта списком.
   Окна: «Выдать шаблон …» (кому — группы, пользователи, устройства; уже выдан — отмечено и недоступно; доступ к протоколам
   одной галочкой; ⚠РФ; «Что изменится»), «Удалить шаблон …» (выдан — два исхода, без выбора кнопка неактивна). Запись —
   договор §3: ver из чтения или из dry, 409 direct_ok — K.directAgain, ⚠РФ — K.rfBox, object_changed — «Обновить».
   Имена — данные: только textContent. */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const ID = "templates";
  const readOnly = !!window.KaskadTelegram;
  const Tpl = K.Tpl, U = K.U, el = K.el, t = K.t, tn = K.tn, icon = K.icon;
  const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
  const arr = (x) => (Array.isArray(x) ? x : []);
  const str = (x) => (x === undefined || x === null ? "" : String(x));
  const txt = (s) => document.createTextNode(s);
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const TID = /^t-[0-9a-f]{6}$/;
  const CAP = { g: "tp.cap.g", u: "tp.cap.u", d: "tp.cap.d" };       // подписи разделов списка «кому» (В1)
  const DEF_PATH = { route: { via: "pool", fail: "block" }, rules: "all_exit", ru_via: "direct" };

  let seq = 0;
  // редактор: E.tpl — шаблон с сервера, E.path / E.sub — черновик разделов (null — раздела нет в шаблоне)
  const E = { id: null, tpl: null, err: null, path: null, sub: null, open: { path: true, sub: false }, box: null, phone: false };

  // ── данные ─────────────────────────────────────────────────────────────
  const res = (k) => K.R[k] || { loaded: false };
  const tdata = () => (res("templates").loaded && res("templates").data ? res("templates").data : { items: [], builtin: [], max: 50 });
  const own = () => tdata().items;
  const builtins = () => tdata().builtin;
  const findT = (id) => own().concat(builtins()).find((x) => x.id === id) || null;
  const groups = () => (res("ugroups").loaded && res("ugroups").data ? res("ugroups").data.items : []);
  const people = () => (res("people").loaded && res("people").data ? res("people").data : { users: [], devices: [] });
  const isBuiltin = (id) => /^b-/.test(str(id));
  const secs = (x) => (isObj(x) && isObj(x.sections) ? x.sections : {});
  const secChips = (x) => ["path", "sub"].filter((k) => isObj(secs(x)[k])).map((k) => U.chip(t("tp.sec." + k), "", { nodot: true }));
  const secNames = (x) => ["path", "sub"].filter((k) => isObj(secs(x)[k])).map((k) => t("tp.sec." + k)).join(" · ");
  const issuedBy = (x) => { const is = arr(x && x.issued).filter(isObj); return { g: is.filter((i) => i.level === "ugroup").length, u: is.filter((i) => i.level === "user").length, d: is.filter((i) => i.level === "device").length, all: is }; };
  const issuedText = (x) => {
    const c = issuedBy(x);
    const parts = [c.g ? tn("tp.toG", c.g) : "", c.u ? tn("tp.toU", c.u) : "", c.d ? tn("tp.toD", c.d) : ""].filter(Boolean);
    return parts.length ? parts.join(" · ") : t("tp.notIssued");
  };
  // полоса «кому выдан»: доли группы · пользователи · устройства (flex-grow через CSSOM — CSP пускает)
  function isBar(x, w) {
    const c = issuedBy(x);
    const bar = el("span", { class: "lv-isb", "aria-hidden": "true" });
    [["g", c.g], ["u", c.u], ["d", c.d]].forEach(([k, n]) => { if (!n) return; const i = el("i", { class: "lv-isb__" + k }); if (i.style) i.style.flexGrow = String(n); bar.append(i); });
    const n = c.all.length;
    const box = el("span", { class: "lv-isc" + (n ? "" : " is-zero"), title: issuedText(x) }, bar, el("b", { text: String(n) }));
    if (w && box.style) box.style.width = w;
    return box;
  }
  const inbTitle = (k) => (K.inboundTitle ? K.inboundTitle(k) : str(k));
  const inbRow = (k) => arr(res("inbounds").data).find((r) => isObj(r) && r.kind === k) || null;
  const recipeKinds = (sub) => (isObj(sub) ? arr(sub.rows).filter(isObj).map((r) => str(r.kind)).filter(Boolean) : []);
  // строки рецепта по порядку: две — «A, затем B» (Т3), больше — через запятую
  const recipeLine = (sub) => { const k = recipeKinds(sub).map(inbTitle); return k.length === 2 ? t("tp.then", { a: k[0], b: k[1] }) : k.join(", "); };
  // описание встроенного карточкой (Т2): путь — «через выходы, при отказе — блок; российские сайты — …», подписка — строки
  function bDesc(x) {
    const s = secs(x), out = [];
    if (isObj(s.path)) {
      const r = isObj(s.path.route) ? s.path.route : {};
      const rt = K.cfgValText(r, "via", { long: true }) + ", " + K.cfgValText(r, "fail");
      const ru = K.cfgValText(s.path, "ru") + (s.path.rules === "ru_direct" ? t("tp.bRf") : "");
      out.push(t("tp.bPath", { r: rt, ru }));
    }
    if (isObj(s.sub)) out.push(t("tp.bSub", { rows: recipeKinds(s.sub).map(inbTitle).join(", ") }));
    return out.join(" ");
  }
  const bIcon = (x) => (isObj(secs(x).sub) && !isObj(secs(x).path) ? "qr-code" : isObj(secs(x).path) && secs(x).path.rules === "ru_direct" ? "split" : "pool");
  const openEditor = (id) => K.goNav("people", { tab: "templates", focus: id });

  // ── запись по договору §3 (как в pages/ugroups.js) ─────────────────────
  function write(send, ui, extra) {
    const ex = Object.assign({}, extra || {});
    ui.place(null);
    return send(ex).then((r) => { ui.ok(r); return true; }, (e) => {
      if (e && e.status === 409 && e.code === "direct_ok") {
        return new Promise((resolve) => {
          let again = false;
          K.directAgain(e, () => { again = true; resolve(write(send, ui, Object.assign(ex, { direct_ok: true }))); }).then(() => { if (!again) { ui.lock(false); resolve(false); } });
        });
      }
      const need = K.rfNeedOf(e && e.data);
      if (need && ui.rf) { ui.rf(need, ex); return false; }        // ex — уже данное согласие (direct_ok): повтор той же кнопкой его не теряет
      if (need) {
        let on = false;
        const go = U.btn(t("tp.rfGo"), "primary", () => { if (on) write(send, ui, Object.assign(ex, K.rfTick(need))); }, { md: true });
        go.disabled = true;
        ui.place(el("div", { class: "lv-rf kk-stack" }, K.rfBox(need, (v) => { on = v; go.disabled = !v; }), el("p", { class: "gx-hint", text: t("rf.saveHint") }), U.actions([go])));
        ui.lock(true);
        return false;
      }
      if (e && e.status === 409 && e.code === "object_changed") {
        ui.place(U.al("warning", t("tp.changedT"), t("tp.changedS"), { btns: [U.btn(t("tp.reload"), "tertiary", () => { K.loadAll(["templates", "people", "ugroups"]); if (ui.reload) ui.reload(); }, { icon: "arrow-rotate-right" })] }));
        return false;
      }
      if (ui.fail && ui.fail(e)) return false;
      ui.place(U.al("danger", null, str(e && e.message) || t("tp.err")));
      return false;
    });
  }
  const placeIn = (host) => (n) => { host.replaceChildren(...(n ? [n] : [])); host.hidden = !n; };
  // ⚠РФ в окне (кадр В1·РФ): блок с галочкой в теле, подсказка в подвале, главная кнопка неактивна без галочки;
  // с галочкой повтор идёт той же кнопкой — st.rf добавляется к телу запроса: галочка и то, что уже подтвердили до неё
  // (ex — direct_ok «Пускать напрямую?»: сервер спрашивает его раньше ⚠РФ, без него окно открылось бы второй раз,
  // REV-3316-pull Н6). Сброс st.rf (смена выбора, исхода) сбрасывает и их — выбор новый, спросить заново
  const rfIn = (host, ok, foot, st) => (need, ex) => {
    st.rf = null;
    const had = Object.assign({}, ex || {});
    placeIn(host)(el("div", { class: "lv-rf" }, K.rfBox(need, (v) => { st.rf = v ? Object.assign({}, had, K.rfTick(need)) : null; ok.disabled = !v; })));
    if (foot) foot.textContent = t("rf.saveHint");
    ok.disabled = true;
  };
  const slot = () => { const n = el("div"); n.hidden = true; return n; };
  const reloadAll = () => K.loadAll(["templates", "people", "ugroups"]);

  // ── Т1 / Т2: список ────────────────────────────────────────────────────
  function listCompute() {
    const r = res("templates");
    return { st: r.loaded ? (r.missing ? "missing" : "ready") : r.error ? "error" : "loading", err: r.error ? str(r.error.message || r.error) : "", d: JSON.stringify(tdata()), ph: K.isPhone() };
  }
  function ownMenu(x) {
    return U.menu([{ label: t("tp.edit"), icon: "pencil", on: () => openEditor(x.id) }, { label: t("tp.issue"), icon: "file-text", on: () => issueDialog(x.id) },
      { label: t("tp.rename"), icon: "pencil", on: () => renameDialog(x.id) }, { sep: true, label: t("tp.del"), icon: "trash-bin", danger: true, on: () => delDialog(x.id) }],
    { aria: t("c.moreOf", { title: x.name }), cls: "ga-btn--xs" });
  }
  function listDesk() {
    const items = own(), bs = builtins();
    const add = U.btn(t("tp.add"), "primary", () => newDialog(), { icon: "plus", md: true, aria: t("tp.newT") });
    if (!items.length) {
      return [el("div", { class: "lv-phead" }, el("div", { class: "lv-phead__b" }, el("h2", { class: "lv-phead__t", text: t("tp.emptyT") }), el("p", { class: "lv-phead__s", text: t("tp.emptyS") })),
        el("div", { class: "lv-phead__a" }, add)),
      el("div", { class: "lv-bcards" }, bs.map((x) => el("div", { class: "gx-tc lv-bcard", "data-tpl": x.id },
        el("div", { class: "lv-bcard__h" }, el("span", { class: "lv-v__i" }, icon(bIcon(x), 14)), el("div", { class: "lv-bcard__b" }, el("span", { class: "lv-bcard__t", text: x.name }), el("p", { class: "lv-bcard__d", text: bDesc(x) }))),
        el("div", { class: "lv-bcard__a" }, U.btn(t("tp.issue"), "tertiary", () => issueDialog(x.id)), U.btn(t("tp.copy"), "ghost", () => copyBuiltin(x.id))))))];
    }
    const head = el("div", { class: "lv-phead" }, el("div", { class: "lv-phead__b" }, el("p", { class: "lv-phead__s", text: t("tp.lead") })),
      el("div", { class: "lv-phead__a" }, el("span", { class: "lv-cnt", text: t("tp.count", { n: items.length, max: tdata().max }) }), add));
    const row = (x) => {
      const r = el("div", { class: "gx-xt__r", "data-tpl": x.id, tabindex: "-1" }, isBar(x),
        el("span", { class: "lv-tpn" }, el("span", { class: "lv-tpn__n" }, el("span", { text: x.name, title: x.name }))),
        el("span", { class: "gx-xt__c lv-c-sec" }, el("span", { class: "lv-secs" }, ...secChips(x))),
        el("span", { class: "gx-xt__c lv-c-iss" }, el("span", { class: "gx-xt__t", text: issuedText(x), title: issuedText(x) })),
        el("span", { class: "gx-xt__acts" }, U.btn(t("tp.issue"), "ghost", () => issueDialog(x.id)), ownMenu(x)));
      r.addEventListener("click", (ev) => { if (!ev.target.closest || !ev.target.closest("button, a")) openEditor(x.id); });
      return el("div", { class: "gx-xt__g" }, r);
    };
    const mine = el("div", { class: "gx-xt lv-tpx" },
      el("div", { class: "gx-xt__hw" }, el("div", { class: "gx-xt__h" }, el("span", { text: t("tp.hIssued") }), el("span", { text: t("tp.hName") }), el("span", { class: "lv-c-sec", text: t("tp.hSecs") }),
        el("span", { class: "lv-c-iss", text: t("tp.hIss") }), el("span", { class: "gx-xt__end" }))),
      el("div", { class: "gx-xt__list" }, items.map(row)),
      el("div", { class: "lv-ugfoot" }, el("span", { class: "lv-isl" }, el("span", { text: t("tp.lgG") }), el("span", { class: "is-u", text: t("tp.lgU") }), el("span", { class: "is-d", text: t("tp.lgD") }))));
    // r3 п. 8: встроенные — та же сетка колонок, что у своих (lv-tpx): первая колонка пустая (связью не выдаются, серых
    // заглушек нет), заголовок — на две колонки; «Сделать свой» — в колонке «выдан» у правого края, «Выдать» — в колонке
    // действий с того же x, что у своих. lv-tpx--bi — только метка таблицы встроенных (своей сетки у неё нет)
    const bi = bs.length ? el("div", { class: "gx-xt lv-tpx lv-tpx--bi" },
      el("div", { class: "gx-xt__hw" }, el("div", { class: "gx-xt__h" }, el("span", { class: "lv-c-span2", text: t("tp.hBuiltin") }), el("span", { class: "lv-c-sec", text: t("tp.hSecs") }), el("span", { class: "gx-xt__end" }))),
      el("div", { class: "gx-xt__list" }, bs.map((x) => el("div", { class: "gx-xt__g" }, el("div", { class: "gx-xt__r gx-xt__r--bi", "data-tpl": x.id }, el("span", { class: "lv-c-isc" }),
        el("span", { class: "lv-tpn" }, el("span", { class: "lv-tpn__n" }, el("span", { text: x.name, title: x.name }))),
        el("span", { class: "gx-xt__c lv-c-sec" }, el("span", { class: "lv-secs" }, ...secChips(x))),
        el("span", { class: "gx-xt__c lv-c-mk" }, U.btn(t("tp.copy"), "ghost", () => copyBuiltin(x.id))),
        el("span", { class: "gx-xt__acts" }, U.btn(t("tp.issue"), "ghost", () => issueDialog(x.id)))))))) : null;
    return [head, mine, bi];
  }
  function listPhone() {
    const items = own(), bs = builtins();
    const ownRows = items.map((x) => {
      const c = issuedBy(x);
      const isb = isBar(x).firstChild;
      if (isb.style) { isb.style.width = "64px"; isb.style.flex = "none"; }
      const one = ["path", "sub"].filter((k) => isObj(secs(x)[k]));
      const sub = c.all.length ? issuedText(x) + (one.length === 1 ? " · " + t("tp.sec." + one[0]) : "") : secNames(x);
      const b = el("button", { type: "button", class: "gx-mrow", "data-tpl": x.id, "aria-label": [x.name, issuedText(x)].join(", ") }, el("span", { class: "gx-mrow__ic" }, icon("file-text", 20)),
        el("span", { class: "gx-mrow__b" }, el("span", { class: "gx-mrow__t", text: x.name }), el("span", { class: "kk-prow__sp" }, isb, el("span", { class: "gx-mrow__s", text: sub }))),
        el("span", { class: "gx-mrow__end" }, el("span", { class: "gx-mrow__chev" }, icon("chevron-right", 16))));
      if (readOnly) {
        b.disabled = true;
        b.querySelector(".gx-mrow__end").remove();
      } else b.addEventListener("click", () => openEditor(x.id));
      return b;
    });
    const biRows = bs.map((x) => el("div", { class: "gx-mrow gx-mrow--static", "data-tpl": x.id }, el("span", { class: "gx-mrow__ic" }, icon(bIcon(x), 20)),
      el("span", { class: "gx-mrow__b" }, el("span", { class: "gx-mrow__t", text: x.name }), el("span", { class: "gx-mrow__s", text: secNames(x) + " · " + t("tp.builtin"), title: secNames(x) + " · " + t("tp.builtin") })),
      readOnly ? null : el("span", { class: "gx-mrow__end" }, U.btn(t("tp.issue"), "tertiary", () => issueDialog(x.id)),
        U.menu([{ label: t("tp.copy"), icon: "copy", on: () => copyBuiltin(x.id) }], { aria: t("c.moreOf", { title: x.name }) }))));
    const out = [];
    if (items.length) out.push(el("div", { class: "gx-msec" }, el("div", { class: "gx-msec__h" }, el("p", { class: "gx-msec__t", text: t("tp.count", { n: items.length, max: tdata().max }) })), el("div", { class: "gx-mlist" }, ownRows)));
    else if (!readOnly) out.push(el("div", { class: "lv-phead" }, el("div", { class: "lv-phead__b" }, el("h2", { class: "lv-phead__t", text: t("tp.emptyT") }), el("p", { class: "lv-phead__s", text: t("tp.emptyS") }))));
    if (bs.length) out.push(el("div", { class: "gx-msec" }, el("div", { class: "gx-msec__h" }, el("p", { class: "gx-msec__t", text: t("tp.hBuiltinS") })), el("div", { class: "gx-mlist" }, biRows)));
    return out;
  }
  function listRender(v) {
    if (v.st === "loading") return Tpl.state("loading", { rows: 3, card: true });
    if (v.st === "missing") return Tpl.state("empty", { icon: "clock", title: t("tp.notYetT"), text: t("tp.notYet") });
    if (v.st === "error") return Tpl.state("error", { text: v.err || t("tp.err"), onRetry: () => K.loadAll(["templates"]) });
    return el("div", { class: "kk-stack" }, readOnly ? el("p", { class: "gx-hint", text: t("tg.templatesWeb") }) : null,
      ...(v.ph || readOnly ? listPhone() : listDesk()).filter(Boolean));
  }

  // ── Т3: редактор ───────────────────────────────────────────────────────
  // редакторы «Куда» и «Российские сайты» строятся по R.policy и R.exits один раз; протоколы рецепта — по R.inbounds
  const editorRes = () => K.loadAll(["policy", "exits", "inbounds"].filter((k) => K.R[k] && !K.R[k].loaded)).catch(() => null);
  function loadEditor(id, box, phone) {
    const mine = ++seq;
    Object.assign(E, { id, tpl: null, err: null, path: null, sub: null, box, phone });
    drawEditor();
    Promise.all([K.API.templates.get(id), editorRes()]).then(([x]) => {
      if (mine !== seq) return;
      E.tpl = isObj(x) && isObj(x.template) ? x.template : x;
      E.path = isObj(secs(E.tpl).path) ? JSON.parse(JSON.stringify(secs(E.tpl).path)) : null;
      E.sub = isObj(secs(E.tpl).sub) ? JSON.parse(JSON.stringify(secs(E.tpl).sub)) : null;
      drawEditor();
      if (K.rehead) K.rehead();                          // шапка «Шаблоны › <имя>» — имя пришло только сейчас
    }, (e) => { if (mine === seq) { E.err = e; drawEditor(); } });
  }
  const savedPath = () => (isObj(secs(E.tpl).path) ? secs(E.tpl).path : null);
  const savedSub = () => (isObj(secs(E.tpl).sub) ? secs(E.tpl).sub : null);
  // сколько изменений: поле «Куда», «Российские сайты», раздел включён/выключен, подписка
  function dirtyN() {
    if (!E.tpl) return 0;
    const sp = savedPath(), ss = savedSub();
    let n = 0;
    if (!!sp !== !!E.path) n += 1;
    else if (sp && E.path) { if (!same(sp.route, E.path.route)) n += 1; if (sp.rules !== E.path.rules || sp.ru_via !== E.path.ru_via) n += 1; }
    if (!!ss !== !!E.sub) n += 1;
    else if (ss && E.sub && !same(ss, E.sub)) n += 1;
    return n;
  }
  // какие разделы правятся — для подписи окна Р1 («Изменений: 2 — путь трафика»)
  const secDirty = () => [same(savedPath(), E.path) ? "" : t("tp.sec.path"), same(savedSub(), E.sub) ? "" : t("tp.sec.sub")].filter(Boolean).join(", ").toLowerCase();
  const bodySections = () => { const o = {}; if (E.path) o.path = E.path; if (E.sub) o.sub = E.sub; return o; };
  function secCard(key, ic, title, sum, on, body) {
    const sw = el("button", { type: "button", class: "gx-xt__sw", role: "switch", "aria-checked": String(!!on), "aria-label": t("tp.inTpl") + ": " + title }, el("span", { class: "gx-track" }));
    sw.addEventListener("click", (ev) => { ev.stopPropagation(); toggleSec(key); });
    const chev = el("button", { type: "button", class: "ga-btn ga-btn--ghost ga-btn--sm ga-btn--icon", "aria-expanded": String(!!(on && E.open[key])), "aria-label": title, disabled: on ? null : true }, icon(on && E.open[key] ? "chevron-down" : "chevron-right", 16));   // Т3: свёрнут — «›»
    chev.addEventListener("click", () => { E.open[key] = !E.open[key]; drawEditor(); });
    return el("div", { class: "lv-sec" + (on ? "" : " is-off"), "data-sec": key },
      el("div", { class: "lv-sec__h" }, el("span", { class: "lv-sec__ic" }, icon(ic, 20)), el("span", { class: "lv-sec__b" }, el("span", { class: "lv-sec__t", text: title }), el("span", { class: "lv-sec__s", text: sum, title: sum })),
        el("span", { class: "lv-sec__sw" }, E.phone ? null : txt(on ? t("tp.inTpl") : t("tp.notInTpl")), sw), chev),   // телефон: подпись — в aria-label переключателя
      on && E.open[key] ? el("div", { class: "lv-sec__body" }, body) : null);
  }
  function toggleSec(key) {
    if (key === "path") E.path = E.path ? null : JSON.parse(JSON.stringify(savedPath() || DEF_PATH));
    else E.sub = E.sub ? null : JSON.parse(JSON.stringify(savedSub() || { v: 1, rows: [] }));
    if ((key === "path" ? E.path : E.sub)) E.open[key] = true;
    drawEditor();
  }
  function pathBody() {
    const sp = savedPath() || DEF_PATH;
    const routeDirty = !same(sp.route, E.path.route), ruDirty = sp.rules !== E.path.rules || sp.ru_via !== E.path.ru_via;
    // «было → стало» — только изменённая часть (Т3: «напрямую → блок» у «Если выходы недоступны»)
    const viaSame = isObj(sp.route) && isObj(E.path.route) && sp.route.via === E.path.route.via;
    const rv = (r) => (viaSame ? t(isObj(r) && r.fail === "direct" ? "lv.v.direct" : "lv.v.block") : K.cfgValText(r, "via"));
    const fld = (key, label, ed, dirty, was, now) => el("div", { class: "lv-fld" + (dirty ? " is-dirty" : ""), "data-fld": key }, el("span", { class: "lv-fld__k", text: label }),
      el("span", { class: "lv-fld__v" }, ed, dirty ? K.cfgWas(was, now) : null), el("span", { class: "lv-fld__a" }));
    // r3 п. 5: «Куда» через выходы — одно поле в две строки сетки (lv-fld--2): «Куда» и «Если выходы недоступны» — в
    // колонке подписей, оба выбора — с левого края значений, одни действия и одна подложка изменений на обе строки;
    // «было → станет» — в конце той строки, что изменилась
    const routeFld = () => {
      const w = routeDirty ? K.cfgWas(rv(sp.route), rv(E.path.route)) : null;
      const ed = K.cfgRouteEditor(E.path.route, (v) => { E.path.route = { via: v.via, fail: v.fail }; drawEditor(); }, { split: true, was: viaSame ? { fail: w } : { main: w } });
      if (!ed.lvTwo) return el("div", { class: "lv-fld" + (routeDirty ? " is-dirty" : ""), "data-fld": "route" }, el("span", { class: "lv-fld__k", text: t("pm.route") }),
        el("span", { class: "lv-fld__v" }, ed, viaSame ? w : null), el("span", { class: "lv-fld__a" }));
      return el("div", { class: "lv-fld lv-fld--2" + (routeDirty ? " is-dirty" : ""), "data-fld": "route" }, el("span", { class: "lv-fld__k", text: t("pm.route") }),
        el("span", { class: "lv-fld__v" }, ed), el("span", { class: "lv-fld__a" }),
        el("span", { class: "lv-fld__k lv-fld__k2", text: t("lv.re.fail") }), el("span", { class: "lv-fld__v lv-fld__v2" }, ed.lvFail));
    };
    return el("div", { class: "lv-fw" }, el("div", { class: "lv-flds" },
      routeFld(),
      fld("ru", t("pm.ru"), K.cfgRuEditor(E.path, (v) => { E.path.rules = v.rules; E.path.ru_via = v.ru_via; drawEditor(); }), ruDirty, K.cfgValText(sp, "ru"), K.cfgValText(E.path, "ru"))));
  }
  // подписка: редактор рецепта полосы Б, если он есть; иначе строки рецепта по порядку (как увидит приложение)
  function subBody() {
    const host = el("div", { class: "kk-stack", "data-sub-editor": "" });
    const fallback = () => {
      const kinds = recipeKinds(E.sub);
      host.replaceChildren(kinds.length ? el("ol", { class: "lv-rcp" }, kinds.map((k) => el("li", { class: "lv-rcp__r" }, el("span"), el("span"), el("span"), el("i", { class: "gx-dot gx-dot--on" }),
        el("span", { class: "lv-rcp__b" }, el("span", { class: "lv-rcp__n", text: inbTitle(k) }), el("span", { class: "lv-rcp__a", text: t("tp.addrMain") }))))) : U.p(t("tp.subEmpty")));
    };
    fallback();
    K.loadPart("sub-recipe").then((pt) => {
      if (!host.isConnected && host.parentNode) return;
      if (pt && typeof pt.editor === "function") pt.editor(host, { recipe: E.sub, level: "template", onChange: (r) => { E.sub = r; drawEditor(); } });
    }, () => { /* редактора рецепта ещё нет — строки списком */ });
    return host;
  }
  function drawEditor() {
    const box = E.box;
    if (!box) return;
    if (E.err) { box.replaceChildren(E.err.status === 404 ? Tpl.state("empty", { icon: "file-text", title: t("tp.gone"), text: "", action: U.btn(t("tp.backList"), "tertiary", () => K.goNav("people", { tab: "templates" }), { md: true }) })
      : Tpl.state("error", { text: str(E.err.message) || t("tp.err"), onRetry: () => loadEditor(E.id, box, E.phone) })); return; }
    if (!E.tpl) { box.replaceChildren(Tpl.state("loading", { rows: 4, card: true })); return; }
    const x = E.tpl, c = issuedBy(x), n = dirtyN();
    const head = el("div", { class: "lv-phead" }, el("div", { class: "lv-phead__b" }, el("p", { class: "lv-phead__s", text: (c.all.length ? t("tp.issuedLead", { s: issuedText(x) }) : t("tp.notIssuedLead")) })),
      el("div", { class: "lv-phead__a" }, E.phone ? null : isBar(x, "120px"), U.btn(t("tp.issue"), "tertiary", () => issueDialog(x.id)), ownMenu(x)));
    const pathSum = E.path ? t("tp.sec.pathS") : t("tp.pathSum");
    const subSum = E.sub ? (recipeLine(E.sub) ? t("tp.subSum", { name: x.name, rows: recipeLine(E.sub) }) : t("tp.subEmpty")) : t("tp.subSumOff");
    const kids = [head, secCard("path", "route", t("tp.sec.pathT"), pathSum, !!E.path, E.path ? pathBody() : null),
      secCard("sub", "qr-code", t("tp.sec.subT"), subSum, !!E.sub, E.sub ? subBody() : null)];
    if (n) {
      kids.push(el("div", { class: "lv-dbar" }, el("span", { class: "gx-dirty", text: t("lv.dirty", { n }) }), U.btn(t("ps.chg"), "link", () => saveDialog(true)),
        el("span", { class: "lv-dbar__sp" }), U.btn(t("tp.revert"), "tertiary", () => { E.path = savedPath() ? JSON.parse(JSON.stringify(savedPath())) : null; E.sub = savedSub() ? JSON.parse(JSON.stringify(savedSub())) : null; drawEditor(); }, { md: true }),
        U.btn(t("c.save"), "primary", () => saveDialog(false), { md: true })));
    }
    box.replaceChildren(el("div", { class: "kk-stack" }, ...kids));
  }
  // Р1: «Сохранить шаблон …?» — «Что изменится» по ?dry=1 у всех, кому выдан; не выдан и просто «Сохранить» — без окна
  function saveDialog(look) {
    const x = E.tpl;
    const body = { ver: str(x.ver), sections: bodySections() };
    const issued = issuedBy(x).all.length;
    const after = () => { K.toast(t("tp.saved"), "", "success"); reloadAll(); loadEditor(E.id, E.box, E.phone); };
    // не выдан: сразу запись; отказ (⚠РФ, «уже изменили», ошибка) — окно Р1, оно покажет причину и повторит
    if (!issued && !look) {
      write((ex) => K.API.templates.put(x.id, Object.assign({}, body, ex)), { place: (nd) => { if (nd) saveDialog(true); }, lock: () => {}, rf: () => saveDialog(true), ok: after });
      return null;
    }
    const chg = el("div", {}, K.cfgChanges(null, { wait: true }));
    const err = slot(), st = { rf: null };
    const ok = U.btn(t("c.save"), "primary", () => go(), { md: true });
    ok.disabled = true;
    const foot = el("span", { class: "gx-hint" });
    const d = K.openDialog({ icon: "file-text", title: t("tp.saveT", { name: x.name }), sub: t("lv.dirty", { n: dirtyN() }) + (secDirty() ? " — " + secDirty() : ""), size: "660px", blocks: [chg, err] });
    d.setFoot([foot, U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), ok]);
    const lead = issued ? t("tp.issuedTo", { s: issuedText(x), names: issuedBy(x).all.map((i) => "«" + str(i.name || i.id) + "»").slice(0, 4).join(", ") }) : "";
    const pathOnly = same(savedSub(), E.sub), subOnly = same(savedPath(), E.path);
    K.API.templates.put(x.id, body, true).then((r) => {
      const c = K.cfgChanges(r && r.changes, { lead });
      // «Подписка не меняется — правка только пути» (Р1) / наоборот — пунктом под числами
      const note = pathOnly && !arr(r && r.changes && r.changes.sub).length ? t("tp.subSame") : subOnly && !arr(r && r.changes && r.changes.path).length ? t("tp.pathSame") : "";
      const ul = c.querySelector ? c.querySelector(".gx-impact") : null;
      if (note && ul) ul.append(el("li", { class: "gx-impact__i gx-impact__i--soft" }, el("span", { class: "gx-impact__m" }, icon(pathOnly ? "qr-code" : "route", 14)), el("span", { text: note })));
      chg.replaceChildren(c); ok.disabled = false;
    },
      (e) => chg.replaceChildren(K.cfgChanges(null, { err: str(e && e.message) || t("tp.err") })));
    function go() {
      ok.disabled = true;
      write((ex) => K.API.templates.put(x.id, Object.assign({}, body, st.rf || {}, ex)), { place: (nd) => { placeIn(err)(nd); ok.disabled = false; }, lock: (v) => { ok.disabled = !!v; },
        rf: rfIn(err, ok, foot, st), ok: () => { d.close(); after(); }, reload: () => { d.close(); loadEditor(E.id, E.box, E.phone); } });
    }
    return d;
  }

  // ── В1: «Выдать шаблон …» ──────────────────────────────────────────────
  // pre — цели заранее («ugroup:ug-…» из «⋯» группы); у встроенного — копия «… (копия)» и выдача ей (договор §7.1)
  function issueDialog(tid, pre) {
    if (readOnly) return K.toast(t("tg.templatesWeb"), "", "info");
    const x = findT(tid);
    if (!x) { K.toast(t("tp.gone"), "", "danger"); return null; }
    const bi = isBuiltin(x.id), phone = K.isPhone();
    const given = {};
    issuedBy(x).all.forEach((i) => { given[i.level + ":" + i.id] = true; });
    const st = { sel: arr(pre).filter((k) => !given[k]), q: "", grant: true, dry: null, n: 0, timer: 0, ver: bi ? null : str(x.ver), rf: null };
    const q = el("input", { type: "search", placeholder: t("tp.searchPh"), "aria-label": t("tp.searchPh"), autocomplete: "off", spellcheck: "false" });
    q.addEventListener("input", () => { st.q = q.value.trim().toLowerCase(); drawList(); });
    const list = el("div", { class: "kk-ulist", role: "group", "aria-label": t("tp.whom") });
    const users = people().users, devs = people().devices;
    const userGroup = (uid) => groups().find((g) => g.users.indexOf(uid) >= 0) || null;
    const devN = (uids) => arr(uids).reduce((s, uid) => { const u = users.find((v) => v.id === uid); return s + (u ? u.devices.length : 0); }, 0);
    const devS = (n) => (n ? tn("tp.nDevs", n) : t("tp.noDevs"));
    const rowsAll = [].concat(
      groups().map((g) => ({ key: "ugroup:" + g.id, cap: "g", name: g.name, s: tn("tp.nUsers", g.users.length) + " · " + devS(devN(g.users)), g })),
      users.map((u) => { const g = userGroup(u.id); return { key: "user:" + u.id, cap: "u", name: u.name, s: devS(u.devices.length) + " · " + (g ? t("tp.inGroup", { name: g.name }) : t("tp.noGroup")) }; }),
      devs.map((d) => { const u = users.find((v) => v.id === d.user); return { key: "device:" + d.id, cap: "d", name: d.name, s: u ? u.name : "" }; }));
    function drawList() {
      const rows = rowsAll.filter((r) => !st.q || str(r.name).toLowerCase().indexOf(st.q) >= 0);
      const out = [];
      ["g", "u", "d"].forEach((cap) => {
        const part = rows.filter((r) => r.cap === cap);
        if (!part.length) return;
        out.push(el("div", { class: "kk-ulist__cap", text: t(CAP[cap]) }));
        part.forEach((r) => {
          const was = !!given[r.key], on = was || st.sel.indexOf(r.key) >= 0;
          const b = el("button", { type: "button", class: "gx-check__i", role: "checkbox", "aria-checked": String(on), "aria-disabled": was ? "true" : null, "data-key": r.key },
            el("span", { class: "gx-box" }, icon("check", 14)), el("span", { class: "kk-ulist__b" }, el("span", { class: "kk-ulist__n", text: r.name }), el("span", { class: "kk-ulist__s", text: r.s })),
            el("span", { class: "kk-ulist__e" }, was ? txt(t("tp.given")) : r.g ? el("span", { class: "lv-ugm", "aria-hidden": "true", text: Array.from(str(r.g.name).replace(/\s+/g, "")).slice(0, 2).join("").toUpperCase() }) : null));
          if (!was) b.addEventListener("click", () => { const i = st.sel.indexOf(r.key); if (i >= 0) st.sel.splice(i, 1); else st.sel.push(r.key); drawList(); kick(); });
          out.push(b);
        });
      });
      list.replaceChildren(...(out.length ? out : [el("p", { class: "kk-ulist__s kk-ulist__none", text: t("tp.nobody") })]));
    }
    // доступ к протоколам — одной галочкой; протоколы рецепта плашками, неустановленный на узле — пунктиром и ссылкой
    const kinds = recipeKinds(secs(x).sub);
    const installed = (k) => { const r = inbRow(k); return !res("inbounds").loaded || (!!r && r.installed !== false); };
    const grantErr = slot();
    const grant = kinds.length ? (() => {
      const chk = el("button", { type: "button", class: "gx-check__i", role: "checkbox", "aria-checked": String(st.grant) }, el("span", { class: "gx-box" }, icon("check", 14)),
        el("span", { class: "kk-ulist__b" }, el("span", { class: "kk-ulist__n", text: t("tp.grant") }), el("span", { class: "kk-ulist__s", text: t("tp.grantHint") })));
      chk.addEventListener("click", () => { st.grant = !st.grant; chk.setAttribute("aria-checked", String(st.grant)); kick(); });
      const chips = kinds.map((k) => (installed(k) ? el("span", { class: "gx-chip gx-chip--app", text: inbTitle(k) })
        : el("span", { class: "gx-chip gx-chip--app is-off", text: t("tp.notInstalled", { title: inbTitle(k) }), title: t("tp.notInstalledTip") })));
      const link = kinds.some((k) => !installed(k)) ? U.btn(t("tp.protocols"), "link", () => K.goNav("inbounds", {})) : null;
      grantErr.className = "lv-grant__k";
      return el("div", { class: "lv-grant" }, chk, el("div", { class: "lv-grant__k" }, ...chips, link), grantErr);
    })() : null;
    const grantKinds = () => (st.grant ? kinds.filter(installed) : []);
    const chgBox = el("div", {}, K.cfgChanges(null, { err: t("tp.pickWhom") }));
    const err = slot();
    const copyText = el("span", { text: t("tp.copyLine", { name: t("tp.copyName", { name: x.name }) }) });   // точное имя копии — из dry
    const copyLine = bi ? U.al("plain", null, "") : null;
    if (copyLine) { const tx = copyLine.querySelector ? copyLine.querySelector(".gx-al__text") : null; if (tx) tx.replaceChildren(copyText); else copyLine.append(copyText); }
    const rfHost = slot();
    const left = el("div", { class: "lv-dlg2__l" }, copyLine, el("div", { class: "gx-search-in" }, icon("magnifier", 16), q), list, grant, rfHost);
    const foot = el("span", { class: "gx-hint" });
    const d = K.openDialog({ icon: "file-text", title: t("tp.giveT", { name: x.name }), sub: bi ? t("tp.builtinT") + " · " + secNames(x) : secNames(x) + " — " + t("tp.giveSub"), size: phone ? "lg" : "980px",
      blocks: [el("div", { class: "lv-dlg2" }, el("div", { class: "lv-dlg2__g" }, left, chgBox)), err] });
    const ok = U.btn(t("tp.issue"), "primary", () => go(), { md: true });
    ok.disabled = true;
    d.setFoot([foot, U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), ok]);
    function kick() {
      clearTimeout(st.timer);
      st.dry = null; st.rf = null; ok.disabled = true; foot.textContent = "";
      placeIn(rfHost)(null); placeIn(grantErr)(null);
      if (!st.sel.length) { chgBox.replaceChildren(K.cfgChanges(null, { err: t("tp.pickWhom") })); return; }
      chgBox.replaceChildren(K.cfgChanges(null, { wait: true }));
      const my = ++st.n;
      st.timer = setTimeout(() => {
        const body = { targets: st.sel.slice(), grant: grantKinds() };
        if (st.ver) body.ver = st.ver;
        K.API.templates.issue(x.id, body, true).then((r) => {
          if (my !== st.n) return;
          st.dry = r;
          if (bi && isObj(r && r.template) && r.template.name) copyText.textContent = t("tp.copyLine", { name: str(r.template.name) });
          chgBox.replaceChildren(K.cfgChanges(r && r.changes, {}));
          const dn = arr(r && r.changes && r.changes.direct).length;
          foot.textContent = dn ? tn("tp.thenDirect", dn) : "";
          ok.disabled = false;
        }, (e) => {
          if (my !== st.n) return;
          if (e && e.status === 409 && e.code === "not_installed") { placeIn(grantErr)(el("span", { class: "gx-hint gx-hint--bad lv-err" }, icon("circle-exclamation", 14), txt(str(e.message)))); }
          chgBox.replaceChildren(K.cfgChanges(null, { err: str(e && e.message) || t("tp.err") }));
        });
      }, 300);
    }
    function go() {
      if (!st.dry) return;
      ok.disabled = true;
      const body = { targets: st.sel.slice(), grant: grantKinds(), ver: str(st.dry.ver) };
      write((ex) => K.API.templates.issue(x.id, Object.assign({}, body, st.rf || {}, ex)), {
        place: (n) => { placeIn(err)(n); ok.disabled = false; }, lock: (v) => { ok.disabled = !!v; }, rf: rfIn(rfHost, ok, foot, st),
        fail: (e) => { if (e && e.status === 409 && e.code === "not_installed") { placeIn(grantErr)(el("span", { class: "gx-hint gx-hint--bad lv-err" }, icon("circle-exclamation", 14), txt(str(e.message)))); ok.disabled = false; return true; } return false; },
        ok: (r) => { d.close(); K.toast(t("tp.issued", { name: str(r && r.template && r.template.name) || x.name }), "", "success"); reloadAll(); if (E.box && E.box.isConnected && E.id) loadEditor(E.id, E.box, E.phone); },
        reload: () => { d.close(); } });
    }
    drawList(); kick();
    return d;
  }
  // «Выдать шаблон» из «⋯» группы: сначала какой шаблон, затем окно выдачи с этой группой
  function issuePick(pre) {
    if (readOnly) return K.toast(t("tg.templatesWeb"), "", "info");
    const all = own().concat(builtins());
    if (!all.length) { K.toast(t("tp.noneToGive"), "", "info"); return null; }
    let pick = all[0].id;
    const sel = U.select(all.map((x) => ({ v: x.id, l: x.name + (isBuiltin(x.id) ? " · " + t("tp.builtin") : "") })), pick, (v) => { pick = v; }, { aria: t("tp.which") });
    const d = K.openDialog({ icon: "file-text", title: t("tp.pickT"), size: "sm", blocks: [U.field(t("tp.which"), sel)] });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), U.btn(t("tp.next"), "primary", () => { d.close(); issueDialog(pick, pre); }, { md: true })]);
    return d;
  }

  // ── Р2: «Удалить шаблон …?» ────────────────────────────────────────────
  function delDialog(tid) {
    if (readOnly) return K.toast(t("tg.templatesWeb"), "", "info");
    const x = findT(tid);
    if (!x || isBuiltin(tid)) return null;
    let n = issuedBy(x).all.length;           // список мог устареть: сервер скажет 409 need: outcome — тогда n из ответа
    const st = { outcome: n ? "" : "inherit", dry: null };
    const chg = el("div", {}, K.cfgChanges(null, { err: t(n ? "tp.pickOutcome" : "tp.delNone") }));
    const err = slot(), foot = el("span", { class: "gx-hint" });
    st.rf = null;
    const ok = U.btn(t("tp.delBtn"), "danger", () => go(), { md: true });
    ok.disabled = !!n;
    const radio = () => U.radio([{ title: t("tp.keepCopy"), desc: t("tp.keepCopyD"), on: st.outcome === "unlink", pick: () => choose("unlink") },
      { title: t("lv.asAbove"), desc: t("tp.asAboveD"), on: st.outcome === "inherit", pick: () => choose("inherit") }], { aria: t("tp.outcome") });
    const rbox = el("div", {}, n ? radio() : null);
    const lead = U.p(n ? tn("tp.delIssued", n, { name: x.name }) : t("tp.delText", { name: x.name }));
    const d = K.openDialog({ icon: "trash-bin", tone: "danger", title: t("tp.delT", { name: x.name }), size: "520px",
      blocks: [lead, rbox, chg, err] });
    d.setFoot([foot, U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), ok]);
    function choose(o) {
      st.outcome = o; st.dry = null; st.rf = null; ok.disabled = true; foot.textContent = ""; placeIn(err)(null);
      rbox.replaceChildren(radio());
      chg.replaceChildren(K.cfgChanges(null, { wait: true }));
      K.API.templates.del(x.id, { ver: str(x.ver), outcome: o }, true).then((r) => {
        if (st.outcome !== o) return;
        st.dry = r;
        const c = K.cfgChanges(r && r.changes, { nothing: o === "unlink" ? t("tp.keepNothing") : "" });
        // подписка уровней без своего рецепта (группа, устройство) копией не остаётся — «как выше» (договор §10 п. 4)
        const si = arr(r && r.sub_inherit).filter(isObj);
        if (si.length) c.append(el("p", { class: "gx-vdevs", text: tn("tp.subInherit", si.length, { names: si.map((s) => t(s.level === "ugroup" ? "tp.lvG" : s.level === "device" ? "tp.lvD" : "tp.lvU", { name: str(s.name || s.id) })).join(", ") }) }));
        chg.replaceChildren(c);
        ok.disabled = false;
      }, (e) => { if (st.outcome === o) chg.replaceChildren(K.cfgChanges(null, { err: str(e && e.message) || t("tp.err") })); });
    }
    function go() {
      if (n && !st.outcome) return;
      ok.disabled = true;
      const body = { ver: str(x.ver) };
      if (n) body.outcome = st.outcome;
      write((ex) => K.API.templates.del(x.id, Object.assign({}, body, st.rf || {}, ex)), { place: (nd) => { placeIn(err)(nd); ok.disabled = false; }, lock: (v) => { ok.disabled = !!v; }, rf: rfIn(err, ok, foot, st),
        ok: () => { d.close(); K.toast(t("tp.deleted", { name: x.name }), "", "success"); reloadAll(); if (E.id === x.id) K.goNav("people", { tab: "templates" }); },
        reload: () => d.close(), fail: needOutcome });
    }
    // список устарел: шаблон уже выдан (409 need: outcome, договор §7.1) — окно Р2 с выбором исхода, как у выданного;
    // число — из ответа, список «Шаблонов» перечитать (REV-3316-pull Н8)
    function needOutcome(e) {
      if (!(e && e.status === 409 && isObj(e.data) && e.data.need === "outcome")) return false;
      n = Math.max(arr(e.data.issued).length, 1);
      st.outcome = ""; st.dry = null; st.rf = null; foot.textContent = "";
      lead.textContent = tn("tp.delIssued", n, { name: x.name });
      rbox.replaceChildren(radio());
      chg.replaceChildren(K.cfgChanges(null, { err: t("tp.pickOutcome") }));
      ok.disabled = true;
      reloadAll();
      return true;
    }
    return d;
  }

  // ── новый, переименовать, «Сделать свой» ───────────────────────────────
  function nameDialog(o) {
    if (readOnly) return K.toast(t("tg.templatesWeb"), "", "info");
    const input = U.input({ aria: t("tp.name"), value: o.value || "", max: 40, onEnter: () => go() });
    const hint = el("span", { class: "gx-hint", text: t("tp.nameHint") });
    const err = slot();
    const d = K.openDialog({ icon: "file-text", title: o.title, size: "sm", blocks: [el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("tp.name") }), input, hint), err] });
    const ok = U.btn(o.okLabel, "primary", () => go(), { md: true });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), ok]);
    setTimeout(() => { try { input.focus(); } catch (e) { /* окна нет */ } }, 30);
    function go() {
      const name = input.value.trim();
      if (!name) { input.setAttribute("aria-invalid", "true"); hint.className = "gx-hint gx-hint--bad"; hint.textContent = t("tp.nameLen"); return; }
      ok.disabled = true;
      o.send(name).then((r) => { d.close(); o.ok(r); }, (e) => {
        ok.disabled = false;
        if (e && e.status === 400 && (e.code === "template_name_taken" || (isObj(e.data) && (e.data.reason || e.data.field === "name")))) { input.setAttribute("aria-invalid", "true"); hint.className = "gx-hint gx-hint--bad"; hint.textContent = str(e.message); return; }
        if (e && e.status === 409 && e.code === "object_changed") { placeIn(err)(U.al("warning", t("tp.changedT"), t("tp.changedS"))); return; }
        placeIn(err)(U.al("danger", null, str(e && e.message) || t("tp.err")));
      });
    }
    return d;
  }
  const newDialog = () => nameDialog({ title: t("tp.newT"), okLabel: t("tp.create"), send: (name) => K.API.templates.add({ name, sections: { path: DEF_PATH } }),
    ok: (r) => { reloadAll(); const id = r && isObj(r.template) ? r.template.id : null; K.toast(t("tp.created"), "", "success"); if (id) openEditor(id); } });
  function renameDialog(tid) {
    const x = findT(tid);
    if (!x) return null;
    return nameDialog({ title: t("tp.renameT", { name: x.name }), okLabel: t("c.save"), value: x.name, send: (name) => K.API.templates.put(x.id, { ver: str(E.tpl && E.tpl.id === x.id ? E.tpl.ver : x.ver), name }),
      ok: () => { reloadAll(); K.toast(t("tp.saved"), "", "success"); if (E.id === x.id && E.box && E.box.isConnected) loadEditor(E.id, E.box, E.phone); } });
  }
  function copyBuiltin(bid) {
    return K.API.templates.add({ from_builtin: bid }).then((r) => {
      reloadAll();
      const tp = r && isObj(r.template) ? r.template : null;
      K.toast(t("tp.copied", { name: tp ? str(tp.name) : "" }), "", "success");
      if (tp && TID.test(str(tp.id))) openEditor(tp.id);
    }, (e) => K.toast(t("tp.copyFail"), str(e && e.message), "danger"));
  }

  // ── часть ──────────────────────────────────────────────────────────────
  function build(box, n, phone) {
    if (!readOnly && n && n.focus && TID.test(n.focus)) { loadEditor(n.focus, box, phone); return; }
    ++seq;
    E.id = null; E.box = null;
    box.replaceChildren(K.blk(listCompute, listRender, { cls: "kk-stack" }));
  }
  K.part(ID, {
    build: (box, n) => build(box, n, false),
    phone: (box, n) => build(box, n, true),
    head: (n) => { const x = n && n.focus ? findT(n.focus) || (E.tpl && E.tpl.id === n.focus ? E.tpl : null) : null; return x ? { crumb: [t("n2.ppTpl")], title: x.name } : null; },
    phoneHead: (n) => {
      if (n && n.focus) { const x = findT(n.focus); return { back: { label: t("n2.ppTpl"), go: () => K.goNav("people", { tab: "templates" }) }, title: x ? x.name : t("n2.ppTpl") }; }
      return { back: { label: t("nav.people"), go: () => K.goNav("people", {}) }, title: t("n2.ppTpl"), act: readOnly ? null : { label: t("tp.add"), icon: "plus", on: () => newDialog(), tip: t("tp.newT") } };
    },
    issue: (tid, pre) => issueDialog(tid, pre),
    issuePick: (pre) => issuePick(pre),
    create: () => newDialog(),
    remove: (tid) => delDialog(tid),
    dirty: () => !!(E.box && E.box.isConnected && dirtyN()),
    discard: () => { if (E.tpl) { E.path = savedPath() ? JSON.parse(JSON.stringify(savedPath())) : null; E.sub = savedSub() ? JSON.parse(JSON.stringify(savedSub())) : null; } },
    leave: () => { seq += 1; E.box = null; },
  });
})();
