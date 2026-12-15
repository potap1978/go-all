/* Kaskad 3 — часть «Пользователи › Группы пользователей» (3.3.7.16, полоса В; Claude Design «Kaskad Уровни и шаблоны»
   r2, кадры Г1–Г6, П1, П2, П1·битая; HANDOFF-levels.md §1–§8; договор k3/handoff/briefs/CONTRACT-3316-cfg.md §3–§6).
   K.loadPart("ugroups") грузит pages/ugroups-i18n-ru.js (+ -en.js), затем этот файл; он регистрирует часть K.part().
   Список групп (#people?tab=pgroups): линия за сутки и «в сети» — первыми, имя с составом, путь и подписка «откуда» одной
   фразой, «⋯»; битая ссылка — одно сообщение сверху, в строке — метка «заблокировано». Группа (#people?tab=pgroups&focus=
   ug-…): карта пути по устройствам участников, поля группы «Куда» (с «при отказе» — одно поле) и «Российские сайты» с
   «Изменить здесь · Как выше · Отвязать», подпись — «из шаблона [▾] / как выше». Правка поля — черновик «было → станет»
   (подсвеченные клетки карты, «Что изменится» по ?dry=1, полоса изменений). Окна: «Новая группа» / «Изменить группу»
   (имя, участники, «перейдёт из …», «Что изменится»), «Удалить группу». Запись — договор §3: ver из чтения, 409
   direct_ok — окно «Пускать напрямую?» (K.directAgain), ⚠РФ — блок с галочкой (K.rfBox), 409 object_changed — сообщение
   с «Обновить». Имена — данные: только textContent (K.el / U.*). */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const ID = "ugroups";
  const Tpl = K.Tpl, U = K.U, el = K.el, t = K.t, tn = K.tn, icon = K.icon;
  const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
  const arr = (x) => (Array.isArray(x) ? x : []);
  const str = (x) => (x === undefined || x === null ? "" : String(x));
  const MAX_NAME = 40;
  const UG = /^ug-[0-9a-f]{6}$/;

  let seq = 0;                 // номер сборки: ответы старой сборки мимо
  let draft = null;            // черновик пути или подписки группы (П2): {gid, field, value | tpl | inherit, dry, err}
  let shown = { gid: null, phone: false, box: null };

  // ── данные ─────────────────────────────────────────────────────────────
  const res = (k) => K.R[k] || { loaded: false };
  const groups = () => (res("ugroups").loaded && res("ugroups").data ? res("ugroups").data.items : []);
  const gmax = () => (res("ugroups").data ? res("ugroups").data.max : 50);
  const groupOf = (gid) => groups().find((g) => g.id === gid) || null;
  const people = () => (res("people").loaded && res("people").data ? res("people").data : { users: [], devices: [] });
  const userOf = (uid) => people().users.find((u) => u.id === uid) || null;
  const devsOf = (uids) => arr(uids).reduce((s, uid) => { const u = userOf(uid); return s + (u ? u.devices.length : 0); }, 0);
  const letters = (name) => Array.from(str(name).replace(/\s+/g, "")).slice(0, 2).join("").toUpperCase();
  const mark = (g, cls) => el("span", { class: "lv-ugm" + (cls ? " " + cls : ""), "aria-hidden": "true", text: letters(g && g.name) });
  const groupOfUser = (uid) => groups().find((g) => g.users.indexOf(uid) >= 0) || null;
  const usersLine = (uids) => tn("ug.nUsers", arr(uids).length);
  const devsLine = (n) => (n ? tn("ug.nDevs", n) : t("ug.noDevs"));
  const members = (g) => usersLine(g.users) + " · " + devsLine(devsOf(g.users));
  // строка списка групп отдаёт путь и подписку коротко ({src, tpl, broken: bool}, CONTRACT §5) — тем же «откуда»; поле
  // строки — одно на панель (K.cfgRowField): у подписки «как без рецепта» только по sub.broken (REV-3316-pull Н1)
  const rowField = (x) => K.cfgRowField(x);
  const rowSrc = (x, sub) => K.cfgFrom(rowField(x), { level: "ugroup", sub: !!sub, short: true });
  // битая ссылка строкой списка: причина по тому, что известно (шаблона нет — его id)
  const rowWhy = (x) => (isObj(x) && x.src === "tpl" && isObj(x.tpl) ? t("lv.why.no_tpl", { ref: str(x.tpl.id) || "—" }) : t("ug.brokenOwn"));
  const inbTitle = (k) => { const r = arr(res("inbounds").data).find((x) => isObj(x) && x.kind === k); return r && r.title ? str(r.title) : str(k); };
  const tplItems = () => (res("templates").loaded && res("templates").data ? res("templates").data.items : []);
  const failed = (e, retry) => Tpl.state("error", { text: str(e && e.message) || t("ug.err"), onRetry: retry });
  const notYet = (e) => !!e && e.status === 404 && e.code !== "gone";

  // ── запись по договору §3: 409 direct_ok — «Пускать напрямую?», ⚠РФ — блок с галочкой, object_changed — сообщение ──
  // send(extra) → обещание ответа; ui: {place(node|null) — место под блок ⚠РФ и отказ, lock(bool) — главная кнопка,
  // ok(res)}. Возвращает обещание: true — записано
  function write(send, ui, extra) {
    const ex = Object.assign({}, extra || {});
    ui.place(null);
    return send(ex).then((r) => { ui.ok(r); return true; }, (e) => {
      if (e && e.status === 409 && e.code === "direct_ok") {
        return new Promise((resolve) => {
          let again = false;
          K.directAgain(e, () => { again = true; resolve(write(send, ui, Object.assign(ex, { direct_ok: true }))); }).then(() => { if (!again) resolve(false); });
        });
      }
      const need = K.rfNeedOf(e && e.data);
      if (need) {
        let on = false;
        const go = U.btn(t("ug.rfGo"), "primary", () => { if (on) write(send, ui, Object.assign(ex, K.rfTick(need))); }, { md: true });
        go.disabled = true;
        ui.place(el("div", { class: "lv-rf kk-stack" }, K.rfBox(need, (v) => { on = v; go.disabled = !v; }), el("p", { class: "gx-hint", text: t("rf.saveHint") }), U.actions([go])));
        ui.lock(true);
        return false;
      }
      if (e && e.status === 409 && e.code === "object_changed") {
        ui.place(U.al("warning", t("ug.changedT"), t("ug.changedS"), { btns: [U.btn(t("ug.reload"), "tertiary", () => { K.loadAll(["ugroups", "people"]); if (ui.reload) ui.reload(); }, { icon: "arrow-rotate-right" })] }));
        return false;
      }
      ui.place(U.al("danger", null, str(e && e.message) || t("ug.err")));
      return false;
    });
  }

  // ── Г1 / Г2 / Г6: список групп ─────────────────────────────────────────
  function listCompute() {
    const r = res("ugroups");
    return { st: r.loaded ? (r.missing ? "missing" : "ready") : r.error ? "error" : "loading", err: r.error ? str(r.error.message || r.error) : "",
      g: JSON.stringify(groups()), p: res("people").applied || 0, a: res("activity").applied || 0, ph: K.isPhone() };
  }
  function brokenAlerts(gs, phone) {
    // Г1: и подписка без рецепта — тем же сообщением; телефон (Г6) — коротко, как на доске: «“Гости”: заблокировано — …»
    // и «Выберите путь.» (REV-3316-pull Н9)
    return gs.filter((g) => isObj(g.path) && g.path.broken).map((g) => U.al("danger", t(phone ? "ug.brokenAlM" : "ug.brokenAl", { name: g.name, why: rowWhy(g.path) }),
      t(phone ? "ug.brokenAlMS" : isObj(g.sub) && g.sub.broken ? "ug.brokenAlSub" : "ug.brokenAlS"),
      phone ? {} : { row: true, btns: [U.btn(t("ug.openG", { name: g.name }), "tertiary", () => openGroup(g.id), { sm: true })] }));
  }
  function noGroupLine(phone) {
    const none = people().users.filter((u) => !groupOfUser(u.id));
    if (!none.length) return null;
    const names = none.slice(0, 3).map((u) => u.name).join(", ") + (none.length > 3 ? " " + t("lv.more", { n: none.length - 3 }) : "");
    const show = U.btn(t("ug.show"), "link", () => K.goNav("people", { show: "nogroup" }));
    return el("div", { class: phone ? "gx-more-line" : "lv-ugfoot" }, icon("person", 14),
      el("span", {}, txtOf(t("ug.noneLine")), el("b", { text: String(none.length) }), txtOf(" · " + names)), show);
  }
  const txtOf = (s) => document.createTextNode(s);
  const tiny = (c) => { c.classList.add("gx-chip--tiny"); return c; };
  function groupMenu(g) {
    return U.menu([{ label: t("ug.edit"), icon: "pencil", on: () => editDialog(g.id) }, { label: t("ug.pathSub"), icon: "route", on: () => openGroup(g.id) },
      { label: t("ug.issueTpl"), icon: "file-text", on: () => issueTo(g) }, { sep: true, label: t("ug.del"), icon: "trash-bin", danger: true, on: () => delDialog(g.id) }],
    { aria: t("c.moreOf", { title: g.name }), tip: t("c.more"), cls: "ga-btn--xs" });
  }
  function listDesk(v) {
    const gs = groups();
    const add = U.btn(t("ug.add"), "primary", () => editDialog(null), { icon: "plus", md: true, aria: t("ug.newT") });
    if (!gs.length) return [el("div", { class: "gx-card" }, el("div", { class: "gx-empty" }, el("span", { class: "gx-empty__ic" }, icon("layers", 24)),
      el("p", { class: "gx-empty__x", text: t("ug.empty") }), el("div", { class: "gx-empty__btns" }, add)))];
    const head = el("div", { class: "lv-phead" }, el("div", { class: "lv-phead__b" }, el("p", { class: "lv-phead__s", text: t("ug.lead") })),
      el("div", { class: "lv-phead__a" }, el("span", { class: "lv-cnt", text: t("ug.count", { n: gs.length, max: gmax() }) }), add));
    const row = (g) => {
      const ua = K.ugActivity(g.users);
      const name = el("button", { type: "button", class: "gx-xt__x lv-ugn", "aria-label": t("ug.openG", { name: g.name }) }, mark(g, "lv-ugm--lg"),
        el("span", { class: "lv-ugn__b" }, el("span", { class: "lv-ugn__n", text: g.name, title: g.name }), el("span", { class: "lv-ugn__m", text: members(g), title: members(g) }),
          el("span", { class: "lv-ugn__x" }, pathCellOf(g, true), rowSrc(g.sub, true))));
      name.addEventListener("click", (ev) => { ev.stopPropagation(); openGroup(g.id); });
      const r = el("div", { class: "gx-xt__r", "data-ug": g.id }, ua.act, ua.online, name,
        el("span", { class: "gx-xt__c lv-c-path" }, pathCellOf(g, false)), el("span", { class: "gx-xt__c lv-c-sub" }, rowSrc(g.sub, true)),
        el("span", { class: "gx-xt__acts" }, groupMenu(g)));
      r.addEventListener("click", (ev) => { if (!ev.target.closest || !ev.target.closest("button, a")) openGroup(g.id); });
      return el("div", { class: "gx-xt__g" }, r);
    };
    const table = el("div", { class: "gx-xt lv-ugx" },
      el("div", { class: "gx-xt__hw" }, el("div", { class: "gx-xt__h" }, el("span", { text: t("ug.hAct"), title: t("ug.hAct") }), el("span", { text: t("ug.hOn"), title: t("ug.hOn") }), el("span", { text: t("ug.hName"), title: t("ug.hName") }),
        el("span", { class: "lv-c-path", text: t("ug.hPath") }), el("span", { class: "lv-c-sub", text: t("ug.hSub") }), el("span", { class: "gx-xt__end" }))),
      el("div", { class: "gx-xt__list" }, gs.map(row)), noGroupLine(false));
    return [head].concat(brokenAlerts(gs, false), [table]);
  }
  // путь в строке: битая — метка «заблокировано», иначе «откуда»
  const pathCellOf = (g, sm) => (isObj(g.path) && g.path.broken ? U.chip(t("lv.blocked"), "danger", { nodot: true }) : rowSrc(g.path, false));
  function listPhone() {
    const gs = groups();
    if (!gs.length) return [el("div", { class: "gx-card" }, el("div", { class: "gx-empty" }, el("span", { class: "gx-empty__ic" }, icon("layers", 24)),
      el("p", { class: "gx-empty__x", text: t("ug.empty") }), el("div", { class: "gx-empty__btns" }, U.btn(t("ug.add"), "primary", () => editDialog(null), { icon: "plus", md: true }))))];
    const row = (g) => {
      const ua = K.ugActivity(g.users);
      const broken = isObj(g.path) && g.path.broken;
      const sub = usersLine(g.users) + " · " + (ua.total ? K.cfgFromText(rowField(g.path), { level: "ugroup" }) : t("ug.noDevs"));
      const b = el("button", { type: "button", class: "gx-mrow", "data-ug": g.id, "aria-label": [g.name, sub, broken ? t("lv.blocked") : ""].filter(Boolean).join(", ") }, mark(g, "lv-ugm--lg"),
        el("span", { class: "gx-mrow__b" }, el("span", { class: "gx-mrow__t" }, txtOf(g.name), broken ? txtOf(" ") : null, broken ? tiny(U.chip(t("lv.blocked"), "danger", { nodot: true })) : null),
          ua.line, el("span", { class: "gx-mrow__s", text: sub, title: sub })),
        el("span", { class: "gx-mrow__end" }, el("span", { class: "gx-mrow__chev" }, icon("chevron-right", 16))));
      b.addEventListener("click", () => openGroup(g.id));
      return b;
    };
    return brokenAlerts(gs, true).concat([el("div", { class: "gx-msec" }, el("div", { class: "gx-msec__h" }, el("p", { class: "gx-msec__t", text: t("ug.count", { n: gs.length, max: gmax() }) })),
      el("div", { class: "gx-mlist" }, gs.map(row))), noGroupLine(true)]);
  }
  function listRender(v) {
    if (v.st === "loading") return Tpl.state("loading", { rows: 3, card: true });
    if (v.st === "missing") return Tpl.state("empty", { icon: "clock", title: t("ug.notYetT"), text: t("ug.notYet") });
    if (v.st === "error") return Tpl.state("error", { text: v.err || t("ug.err"), onRetry: () => K.loadAll(["ugroups"]) });
    return el("div", { class: "kk-stack" }, ...(v.ph ? listPhone() : listDesk(v)).filter(Boolean));
  }
  const openGroup = (gid) => K.goNav("people", { tab: "pgroups", focus: gid });

  // ── П1 / П2: группа — карта пути, поля, черновик ───────────────────────
  // состояние экрана группы: ответы paths (карта) и cfg (поля с «откуда»), ver раздела — из cfg
  const G = { gid: null, paths: null, cfg: null, err: null, mine: 0 };
  // редакторы «Куда» и «Российские сайты» строятся по группам выходов и выходам (R.policy, R.exits) один раз — открыли
  // группу по адресу сразу после входа: сначала дождаться их, иначе в списке только «Пул выходов»
  const editorRes = () => K.loadAll(["policy", "exits"].filter((k) => K.R[k] && !K.R[k].loaded)).catch(() => null);
  function loadGroup(gid, box, phone) {
    const mine = ++seq;
    G.gid = gid; G.paths = null; G.cfg = null; G.err = null; G.mine = mine;
    Promise.all([K.API.ugroups.paths(gid), K.API.cfg.get("ugroup", gid), editorRes()]).then(([p, c]) => {
      if (mine !== seq) return;
      G.paths = p; G.cfg = c;
      drawGroup(box, phone);
    }, (e) => {
      if (mine !== seq) return;
      G.err = e;
      drawGroup(box, phone);
    });
    drawGroup(box, phone);
  }
  const pathOf = () => (G.cfg && isObj(G.cfg.path) ? G.cfg.path : {});
  const routeF = () => (isObj(pathOf().route) ? pathOf().route : null);
  const ruF = () => (isObj(pathOf().ru) ? pathOf().ru : null);
  const subF = () => (G.cfg && isObj(G.cfg.sub) ? G.cfg.sub : null);
  // «Отвязать» — только у связи самой группы (CONTRACT §10 п. 5)
  const linkedHere = (f) => isObj(f) && f.src === "tpl" && arr(f.from).length === 1 && isObj(f.from[0]) && f.from[0].level === "ugroup" && f.from[0].id === G.gid;
  const devRows = () => arr(G.paths && G.paths.devices).filter(isObj);
  // путь, который уйдёт в PUT (все три поля, договор §6.3): что правят — из черновика, остальное — как сейчас
  function pathValue() {
    const r = routeF() && isObj(routeF().value) ? routeF().value : { via: "pool", fail: "block" };
    const u = ruF() && isObj(ruF().value) ? ruF().value : { rules: "all_exit", ru_via: "direct" };
    const v = { route: { via: str(r.via) || "pool", fail: r.fail === "direct" ? "direct" : "block" }, rules: u.rules === "ru_direct" ? "ru_direct" : "all_exit", ru_via: str(u.ru_via) || "direct" };
    if (draft && draft.field === "route" && isObj(draft.value)) v.route = { via: draft.value.via, fail: draft.value.fail === "direct" ? "direct" : "block" };
    if (draft && draft.field === "ru" && isObj(draft.value)) { v.rules = draft.value.rules; v.ru_via = draft.value.ru_via; }
    return v;
  }
  // тело записи черновика: путь — value | inherit; подписка — tpl | inherit
  function draftBody() {
    if (!draft) return null;
    if (draft.field === "sub") return draft.inherit ? { section: "sub", inherit: true } : { section: "sub", tpl: draft.tpl };
    if (draft.inherit) return { section: "path", inherit: true };
    return { section: "path", value: pathValue() };
  }
  const verOf = (section) => str(G.cfg && isObj(G.cfg[section]) ? G.cfg[section].ver : "");
  function draftDry(box, phone) {
    const d = draft;
    if (!d) return;
    d.dry = null; d.err = null;
    const b = draftBody();
    K.API.cfg.put("ugroup", G.gid, Object.assign({ ver: verOf(b.section) }, b), true).then((r) => { if (draft === d) { d.dry = r; drawGroup(box, phone); } },
      (e) => { if (draft === d) { d.err = str(e && e.message) || t("ug.err"); drawGroup(box, phone); } });
  }
  function startDraft(field, o, box, phone) {
    draft = Object.assign({ gid: G.gid, field }, o || {});
    drawGroup(box, phone);
    if (draft.value || draft.inherit || draft.tpl) draftDry(box, phone);
  }
  function dropDraft(box, phone) { draft = null; drawGroup(box, phone); }

  // клетка карты: значение плиткой и «откуда»; изменённая черновиком — подложкой, «было → станет»
  function pcell(f, part, chg) {
    const v = isObj(f) ? f.value : null;
    const kids = [K.cfgVal(chg ? chg.after : v, part, { sm: true, bare: true })];   // П1: подпись колонки уже говорит «Если недоступны»
    if (chg) kids.unshift(el("span", { class: "lv-was", text: K.cfgValText(chg.before, part, { bare: true }) }), icon("chevron-right", 14, "lv-arr"));
    const src = K.cfgFrom(f, { level: "device", sm: true, wrap: true });
    return el("div", { class: "lv-pc" + (chg ? " is-chg" : "") }, el("span", { class: "lv-vrow" }, ...kids), src);
  }
  const DEV_ICON = { phone: "smartphone", laptop: "laptop", tv: "tv", router: "router", tablet: "smartphone", pc: "laptop" };
  function openGroupSub(box, phone) {
    K.loadPart("sub-recipe").then((sr) => {
      if (sr && typeof sr.openGroup === "function") sr.openGroup(G.gid, { group: groupOf(G.gid), onSaved: () => loadGroup(G.gid, box, phone) });
    }, (e) => K.toast(t("err.pageLoadT"), str(e && e.message), "danger"));
  }
  function openDevSub(did, dev, box, phone) {
    K.loadPart("sub-recipe").then((sr) => {
      if (sr && typeof sr.openDevice === "function") sr.openDevice(did, { device: dev, onSaved: () => loadGroup(G.gid, box, phone) });
    }, (e) => K.toast(t("err.pageLoadT"), str(e && e.message), "danger"));
  }
  function pathMap(phone, box) {
    const rows = devRows();
    if (!rows.length) return U.p(t("pm.none"));
    const chg = {};
    arr(draft && draft.dry && draft.dry.changes && draft.dry.changes.path).filter(isObj).forEach((x) => { if (isObj(x.device)) chg[x.device.id] = x; });
    const kind = (did) => { const d = people().devices.find((x) => x.id === did); return d ? DEV_ICON[d.kind] || "smartphone" : "smartphone"; };
    const diff = (x, part) => {
      const c = chg[isObj(x.device) ? x.device.id : ""];
      if (!c || !isObj(c.before) || !isObj(c.after)) return null;
      const b = c.before, a = c.after;
      const same = part === "via" ? b.via === a.via : part === "fail" ? b.fail === a.fail : b.rules === a.rules && b.ru_via === a.ru_via;
      return same ? null : { before: b, after: a };
    };
    // легенда телефона (П1m): что в колонках и какие источники встречаются — значок и слово
    const srcs = [];
    rows.forEach((x) => [x.route, x.ru].forEach((f) => { if (!isObj(f)) return; const k = f.src === "tpl" ? "tpl:" + str(isObj(f.tpl) && f.tpl.name) : str(f.src); if (srcs.every((s) => s.k !== k)) srcs.push({ k, f }); }));
    const LG_ICON = { own: "pencil", tpl: "file-text", ugroup: "persons", default: "server" };
    const lg = el("div", { class: "lv-pmap__lg", "aria-hidden": "true" }, el("span", { text: t("pm.lg") }),
      // 12 — осознанно: значок легенды карты под полосой (метка, как на доске r3 lv-pmap__lgs)
      ...srcs.map((s) => el("span", { class: "lv-pmap__lgs" }, icon(LG_ICON[s.f.src] || "server", 12), txtOf(s.f.src === "tpl" ? t("lv.src.tpl", { name: str(isObj(s.f.tpl) && s.f.tpl.name) || "—" }) : s.f.src === "ugroup" ? t("pm.lgGroup") : s.f.src === "own" ? t("lv.src.own") : t("lv.src.default")))));
    return el("div", { class: "lv-pmw" }, lg, el("div", { class: "lv-pmap", role: "table", "aria-label": t("pm.title") },
      el("div", { class: "lv-pmap__h", role: "row" }, el("span", { text: t("pm.title") + " · " + t("pm.dev") }), el("span", { text: t("pm.route") }), el("span", { text: t("pm.ru") }), el("span", { text: t("pm.fail") })),
      rows.map((x) => {
        const did = isObj(x.device) ? str(x.device.id) : "";
        const dname = isObj(x.device) ? str(x.device.name) : "";
        const uname = isObj(x.user) ? str(x.user.name) : "";
        const subBtn = did ? U.btn(t("ug.devSub"), "link", (ev) => { ev.stopPropagation(); openDevSub(did, x.device, box, phone); },
          { aria: t("ug.devSubAria", { name: dname || did }) }) : null;
        if (subBtn) subBtn.setAttribute("data-ug-devsub", did);
        return el("div", { class: "lv-pmap__r", role: "row" },
          el("div", { class: "lv-pc lv-pc--dev" }, icon(kind(did), 20), el("span", { class: "lv-pc__n", text: dname }),
            el("span", { class: "lv-pc__u" }, txtOf(uname), subBtn ? txtOf(" · ") : null, subBtn)),
          pcell(x.route, "via", diff(x, "via")), pcell(x.ru, "ru", diff(x, "ru")), pcell(x.route, "fail", diff(x, "fail")));
      })));
  }
  function fieldRow(key, label, f, part, phone, box) {
    const editing = draft && draft.field === key;
    const v = isObj(f) ? f.value : null;
    const vals = part === "route" ? K.cfgRouteVals(v) : K.cfgVal(v, "ru");
    const acts = [];
    if (!draft) {
      acts.push(U.btn(t("lv.here"), "tertiary", () => startDraft(key, {}, box, phone), { sm: true }));
      if (isObj(f) && f.src !== "default") acts.push(U.btn(t("lv.asAbove"), "ghost", () => startDraft(key, { inherit: true }, box, phone), { sm: true }));
      if (linkedHere(f)) acts.push(U.btn(t("lv.unlink"), "ghost", () => unlink("path", box, phone), { sm: true, tip: t("lv.unlinkKeeps") }));
    }
    let body;
    if (editing && !draft.inherit) {
      // «Изменить здесь»: редактор поля и «было → станет» (П2); значение — то, что уйдёт в PUT
      const now = isObj(draft.value) ? draft.value : null;
      const wasT = (part === "route" ? K.cfgValText(v, "via") : K.cfgValText(v, "ru")) + " · " + K.cfgFromText(f, { level: "ugroup" });
      const nowT = now ? (part === "route" ? K.cfgValText(now, "via", { long: false }) + (now.via !== "direct" && now.via !== "block" ? ", " + K.cfgValText(now, "fail") : "") : K.cfgValText(now, "ru")) + " · " + t("lv.src.own") : "";
      const onPick = (nv) => { draft.value = nv; draftDry(box, phone); };
      const ed = part === "route" ? K.cfgRouteEditor(now || v, onPick) : K.cfgRuEditor(now || v, onPick);
      body = el("span", { class: "lv-fld__v" }, ed, now ? K.cfgWas(wasT, nowT) : el("span", { class: "lv-v lv-v--sm" }, el("span", { class: "lv-was", text: wasT })));
    } else if (editing && draft.inherit) {
      body = el("span", { class: "lv-fld__v" }, vals, K.cfgWas(K.cfgFromText(f, { level: "ugroup" }), t("lv.inherit")));
    } else {
      body = el("span", { class: "lv-fld__v" }, vals, K.cfgFrom(f, { level: "ugroup", full: false }));
    }
    return el("div", { class: "lv-fld" + (editing ? " is-dirty" : "") + (isObj(f) && f.broken ? " is-bad" : ""), "data-fld": key },
      el("span", { class: "lv-fld__k", text: label }), body, el("span", { class: "lv-fld__a" }, ...acts));
  }
  // телефон (П1m): поле строкой «Куда: группа «Основная»», ниже «при отказе · откуда»; действия — в «⋯»
  function fieldMrow(key, label, f, part, box) {
    const v = isObj(f) ? f.value : null;
    const through = part === "route" && isObj(v) && v.via !== "direct" && v.via !== "block";
    const items = [{ label: t("lv.here"), icon: "pencil", on: () => startDraft(key, {}, box, true) }];
    if (isObj(f) && f.src !== "default") items.push({ label: t("lv.asAbove"), icon: "arrow-up-from-line", on: () => startDraft(key, { inherit: true }, box, true) });
    if (linkedHere(f)) items.push({ label: t("lv.unlink"), icon: "link", on: () => unlink("path", box, true) });
    const sub = [through ? K.cfgValText(v, "fail") : "", K.cfgFromText(f, { level: "ugroup" })].filter(Boolean).join(" · ");
    return el("div", { class: "gx-mrow gx-mrow--static" + (isObj(f) && f.broken ? " is-bad" : ""), "data-fld": key },
      el("span", { class: "gx-mrow__gl" }, icon(part === "route" ? (isObj(v) && v.via === "direct" ? "arrow-right-from-square" : isObj(v) && v.via === "block" ? "ban" : "layers") : "split", 20)),
      el("span", { class: "gx-mrow__b" }, el("span", { class: "gx-mrow__t", text: label + ": " + K.cfgValText(v, part === "route" ? "via" : "ru") }), el("span", { class: "gx-mrow__s", text: sub, title: sub })),
      el("span", { class: "gx-mrow__end" }, U.menu(items, { aria: t("c.moreOf", { title: label }) })));
  }
  // подписка группы: шаблон, свой рецепт (Сн7) или «как выше»
  function subRow(phone, box) {
    const f = subF();
    const withSub = tplItems().filter((x) => isObj(x.sections) && isObj(x.sections.sub));
    const cur = draft && draft.field === "sub" ? (draft.inherit ? "" : draft.tpl) : linkedHere(f) ? str(isObj(f.tpl) && f.tpl.id) : "";
    const opts = withSub.map((x) => ({ v: x.id, l: t("lv.src.tpl", { name: x.name }) }));
    if (cur && !opts.some((o) => o.v === cur)) opts.push({ v: cur, l: t("lv.src.tpl", { name: str(isObj(f && f.tpl) ? f.tpl.name || f.tpl.id : cur) }) });
    opts.push({ v: "", l: t("lv.inherit") });
    const sel = U.select(opts, cur, (v) => startDraft("sub", v ? { tpl: v } : { inherit: true }, box, phone), { aria: t("ug.sub") });
    const rows = isObj(f) && isObj(f.value) ? arr(f.value.rows).filter(isObj).map((r) => inbTitle(r.kind)) : [];
    const ownHere = isObj(f) && f.src === "own" && arr(f.from)[0] && f.from[0].level === "ugroup";
    const sum = isObj(f) && f.src === "tpl" && rows.length && !(isObj(f) && f.broken) ? el("span", { class: "lv-src" }, icon("qr-code", 14),
      el("span", { class: "lv-src__t", text: t("ug.subSum", { name: str(isObj(f.tpl) ? f.tpl.name || f.tpl.id : ""), rows: rows.join(", ") }) }))
      : ownHere && rows.length ? el("span", { class: "lv-src" }, icon("qr-code", 14),
        el("span", { class: "lv-src__t", text: t("ug.subOwnSum", { rows: rows.join(", ") }) }))
        : K.cfgFrom(f, { level: "ugroup", sub: true });
    const ownBtn = !draft ? U.btn(t("ug.subOwn"), "tertiary", () => openGroupSub(box, phone), { md: true }) : null;
    if (ownBtn) ownBtn.setAttribute("data-ug-subown", "1");
    const editing = draft && draft.field === "sub";
    if (phone && !draft) return el("div", { class: "gx-mrow gx-mrow--static lv-msub", "data-fld": "sub" }, el("span", { class: "gx-mrow__gl" }, icon("qr-code", 20)),
      el("span", { class: "gx-mrow__b" }, el("span", { class: "gx-mrow__t", text: t("ug.sub") }), sel, sum, ownBtn));
    return el("div", { class: "lv-fld" + (editing ? " is-dirty" : ""), "data-fld": "sub" }, el("span", { class: "lv-fld__k", text: t("ug.sub") }),
      el("span", { class: "lv-fld__v" }, el("span", { class: "lv-pick__row" }, sel, sum)), el("span", { class: "lv-fld__a" }, ownBtn));
  }
  function unlink(section, box, phone) {
    const host = el("div");
    write((ex) => K.API.cfg.unlink("ugroup", G.gid, Object.assign({ section, ver: verOf(section) }, ex)), {
      place: (n) => { if (n) K.toast(t("ug.unlinkFail"), n.textContent || "", "danger"); }, lock: () => {},
      ok: () => { K.toast(t("ug.unlinked"), "", "success"); K.loadAll(["ugroups", "people"]); loadGroup(G.gid, box, phone); }, reload: () => loadGroup(G.gid, box, phone) });
    return host;
  }
  function saveDraft(box, phone, place, lockBtn) {
    const b = draftBody();
    if (!b) return;
    lockBtn(true);
    write((ex) => K.API.cfg.put("ugroup", G.gid, Object.assign({ ver: verOf(b.section) }, b, ex)), {
      place: (n) => { place(n); lockBtn(false); }, lock: (v) => lockBtn(v),
      ok: () => { draft = null; K.toast(t("ug.pathSaved"), "", "success"); K.loadAll(["ugroups", "people"]); loadGroup(G.gid, box, phone); },
      reload: () => { draft = null; loadGroup(G.gid, box, phone); } }).then((done) => { if (!done) lockBtn(false); });
  }
  function drawGroup(box, phone) {
    if (!box) return;
    shown = { gid: G.gid, phone, box };
    const g = groupOf(G.gid);
    if (G.err) { box.replaceChildren(G.err.status === 404 && G.err.code === "gone" ? Tpl.state("empty", { icon: "layers", title: t("ug.gone"), text: "", action: U.btn(t("ug.backList"), "tertiary", () => K.goNav("people", { tab: "pgroups" }), { md: true }) })
      : notYet(G.err) ? Tpl.state("empty", { icon: "clock", title: t("ug.notYetT"), text: t("ug.notYetPaths") }) : failed(G.err, () => loadGroup(G.gid, box, phone))); return; }
    if (!G.cfg || !G.paths || !g) { box.replaceChildren(Tpl.state("loading", { rows: 4, card: true })); return; }
    const route = routeF(), ru = ruF();
    const head = el("div", { class: "lv-phead" }, el("div", { class: "lv-phead__b" }, phone ? null : el("p", { class: "lv-phead__s", text: members(g) + ". " + t("ug.pLead") })),   // П1m: без вводной
      el("div", { class: "lv-phead__a" }, U.btn(t("ug.members.edit"), "ghost", () => editDialog(g.id), { sm: true }), groupMenu(g)));
    const broken = [route, ru].find((f) => isObj(f) && isObj(f.broken));
    const al = broken ? U.al("danger", K.cfgBrokenText(broken), t("ug.brokenS"), { row: true }) : null;
    const same = isObj(route) && isObj(ru) && K.cfgFromText(route, { level: "ugroup" }) === K.cfgFromText(ru, { level: "ugroup" });
    const ttl = broken ? t("ug.pathTn", { name: g.name }) : same ? t("ug.pathT", { s: K.cfgFromText(route, { level: "ugroup" }) }) : t("ug.pathT0");
    // 3.3.7.17 (доска kaskad-mip r2, К1 группа): «Закрепить адрес» и «Строки IPv6» группы — сразу, мимо черновика пути
    const adr = draft || typeof K.lvAddrPick !== "function" ? [] : K.lvAddrPick("ugroup", g, { cfg: G.cfg, reload: () => loadGroup(G.gid, box, phone), bump: () => drawGroup(box, phone) });
    const flds = el("div", { class: "lv-fw" }, el("div", { class: "lv-flds" }, fieldRow("route", t("pm.route"), route, "route", phone, box), fieldRow("ru", t("pm.ru"), ru, "ru", phone, box), subRow(phone, box), ...(phone ? [] : adr)));
    const card = el("div", { class: "gx-card" }, el("div", { class: "gx-card__head" }, el("div", { class: "gx-card__lead" }, el("span", { class: "gx-card__ic" + (broken ? " gx-card__ic--danger" : "") }, icon("route", 20)),
      el("div", { class: "gx-card__tt" }, el("span", { class: "gx-card__title", text: ttl })))), flds);
    const kids = [head, al, pathMap(phone, box)];
    if (phone && !draft) {
      // П1m: путь группы — строками списка телефона, действия в «⋯»; правка — тем же черновиком, что на компьютере
      kids.push(el("div", { class: "gx-msec" }, el("div", { class: "gx-msec__h" }, el("p", { class: "gx-msec__t", text: t("ug.pathPh") })),
        el("div", { class: "gx-mlist" }, fieldMrow("route", t("pm.route"), route, "route", box), fieldMrow("ru", t("pm.ru"), ru, "ru", box), subRow(true, box))),
        adr.length ? el("div", { class: "lv-fw" }, el("div", { class: "lv-flds" }, ...adr)) : null);
    } else if (draft) {
      // черновик: поле слева, «Что изменится» справа (≥ 760), полоса изменений внизу
      const place = el("div");
      place.hidden = true;
      const chg = K.cfgChanges(draft.dry ? draft.dry.changes : null, { wait: !draft.dry && !draft.err, err: draft.err, base: devRows() });
      const save = U.btn(t("c.save"), "primary", () => saveDraft(box, phone, (n) => { place.replaceChildren(...(n ? [n] : [])); place.hidden = !n; }, (v) => { save.disabled = !!v; }), { md: true });
      save.disabled = !draft.dry;
      const bar = el("div", { class: "lv-dbar" }, el("span", { class: "gx-dirty", text: t("lv.dirty", { n: 1 }) }),
        U.btn(t("ps.chg"), "link", () => { try { chg.scrollIntoView({ block: "nearest", behavior: "smooth" }); } catch (e) { /* старый браузер */ } }),
        el("span", { class: "lv-dbar__sp" }), U.btn(t("c.cancel"), "tertiary", () => dropDraft(box, phone), { md: true }), save);
      kids.push(el("div", { class: "lv-dlg2" }, el("div", { class: "lv-dlg2__g" }, card, chg)), place, bar);
    } else kids.push(card);
    box.replaceChildren(el("div", { class: "kk-stack" }, ...kids.filter(Boolean)));
  }

  // ── Г3: «Новая группа» / «Изменить группу» ─────────────────────────────
  function editDialog(gid) {
    const g = gid ? groupOf(gid) : null;
    if (gid && !g) { K.toast(t("ug.gone"), "", "danger"); return; }
    const st = { name: g ? g.name : "", users: g ? g.users.slice() : [], q: "", dry: null, dryErr: "", timer: 0, n: 0, ver: g ? g.ver : null };
    const nameIn = U.input({ aria: t("ug.name"), value: st.name, max: MAX_NAME + 10, onInput: (v) => { st.name = v; nameHint.className = "gx-hint"; nameHint.textContent = t("ug.nameHint"); nameIn.removeAttribute("aria-invalid"); kick(); } });
    const nameHint = el("span", { class: "gx-hint", text: t("ug.nameHint") });
    const nameField = el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("ug.name") }), nameIn, nameHint);
    const cnt = el("span", { class: "gx-opt" });
    const q = el("input", { type: "search", placeholder: t("ug.searchPh"), "aria-label": t("ug.searchPh"), autocomplete: "off", spellcheck: "false" });
    q.addEventListener("input", () => { st.q = q.value.trim().toLowerCase(); drawList(); });
    const list = el("div", { class: "kk-ulist", role: "group", "aria-label": t("ug.membersT") });
    const usersAll = people().users.slice();
    function drawList() {
      const rows = usersAll.filter((u) => !st.q || str(u.name).toLowerCase().indexOf(st.q) >= 0);
      list.replaceChildren(...(rows.length ? rows.map((u) => {
        const on = st.users.indexOf(u.id) >= 0;
        const other = groupOfUser(u.id);
        const moves = on && other && other.id !== gid;
        const s = devsLine(u.devices.length) + (!other ? " · " + t("ug.noGroupS") : "");
        const b = el("button", { type: "button", class: "gx-check__i", role: "checkbox", "aria-checked": String(on), "data-uid": u.id },
          el("span", { class: "gx-box" }, icon("check", 14)),
          el("span", { class: "kk-ulist__b" }, el("span", { class: "kk-ulist__n", text: u.name }), el("span", { class: "kk-ulist__s", text: s })),
          el("span", { class: "kk-ulist__e" + (moves ? " lv-mv" : "") }, moves ? mark(other, "lv-ugm--sm") : null, moves ? txtOf(t("ug.moves", { name: other.name })) : null));
        b.addEventListener("click", () => { const i = st.users.indexOf(u.id); if (i >= 0) st.users.splice(i, 1); else st.users.push(u.id); drawList(); kick(); });
        return b;
      }) : [el("p", { class: "kk-ulist__s kk-ulist__none", text: t("ug.nobody") })]));
      cnt.textContent = t("ug.marked", { n: st.users.length });
    }
    const chgBox = el("div");
    const err = el("div");
    err.hidden = true;
    const place = (n) => { err.replaceChildren(...(n ? [n] : [])); err.hidden = !n; };
    const phone = K.isPhone();
    let chgOpen = !phone;
    function drawChg() {
      const c = K.cfgChanges(st.dry ? st.dry.changes : null, { wait: !st.dry && !st.dryErr, err: st.dryErr, moved: st.dry ? st.dry.moved : null, names: usersAll.reduce((m, u) => { m[u.id] = u.name; return m; }, {}) });
      // Г3: после «Сохранить» будет окно «мимо выходов» — предупредить заранее, под числами
      const dn = st.dry && st.dry.changes ? arr(st.dry.changes.direct).length : 0;
      if (dn) c.append(el("p", { class: "gx-hint", text: tn("ug.thenDirect", dn) }));
      if (!phone) { chgBox.replaceChildren(c); return; }
      const n = st.dry && st.dry.changes ? arr(st.dry.changes.path).length : 0;
      const tog = el("button", { type: "button", class: "gx-mrow gx-mrow--nav", "aria-expanded": String(chgOpen) }, el("span", { class: "gx-mrow__gl" }, icon("list-check", 20)),
        el("span", { class: "gx-mrow__b" }, el("span", { class: "gx-mrow__t", text: t("ps.chg") }), el("span", { class: "gx-mrow__s", text: st.dry ? (n ? tn("lv.chg.path", n) : t("lv.nothing")) : t("lv.counting") })), icon("chevron-down", 16));
      tog.addEventListener("click", () => { chgOpen = !chgOpen; drawChg(); });
      c.hidden = !chgOpen;
      chgBox.replaceChildren(tog, c);
    }
    // «Что изменится» — ?dry=1 после паузы ввода; ответ старой правки — мимо
    function kick() {
      clearTimeout(st.timer);
      st.dry = null; st.dryErr = ""; drawChg();
      const name = st.name.trim();
      if (!name) { st.dryErr = t("ug.nameLen"); drawChg(); return; }
      const my = ++st.n;
      st.timer = setTimeout(() => {
        const body = g ? { ver: st.ver, name, users: st.users.slice() } : { name, users: st.users.slice() };
        (g ? K.API.ugroups.put(g.id, body, true) : K.API.ugroups.add(body, true)).then((r) => { if (my === st.n) { st.dry = r; drawChg(); } },
          (e) => { if (my === st.n) { st.dryErr = str(e && e.message) || t("ug.err"); drawChg(); } });
      }, 350);
    }
    const left = el("div", { class: "lv-dlg2__l" }, nameField, el("div", { class: "gx-field" }, el("span", { class: "gx-field__l gx-field__l--split" }, el("span", { text: t("ug.membersT") }), cnt),
      el("div", { class: "gx-search-in" }, icon("magnifier", 16), q), list));
    const d = K.openDialog({ icon: "persons", title: g ? t("ug.editT", { name: g.name }) : t("ug.newT"), sub: g ? members(g) : null, size: phone ? "lg" : "920px",
      blocks: [el("div", { class: "lv-dlg2" }, el("div", { class: "lv-dlg2__g" }, left, chgBox)), err] });
    const ok = U.btn(g ? t("c.save") : t("ug.create"), "primary", () => go(), { md: true });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true, grow: phone }), ok]);
    drawList(); kick();
    const badName = (msg) => { nameIn.setAttribute("aria-invalid", "true"); nameHint.className = "gx-hint gx-hint--bad"; nameHint.textContent = msg; try { nameIn.focus(); } catch (e) { /* окна нет */ } };
    function go() {
      const name = st.name.trim();
      if (!name || Array.from(name).length > MAX_NAME) { badName(t("ug.nameLen")); return; }
      ok.disabled = true;
      const send = (ex) => (g ? K.API.ugroups.put(g.id, Object.assign({ ver: st.ver, name, users: st.users.slice() }, ex)) : K.API.ugroups.add(Object.assign({ name, users: st.users.slice() }, ex)));
      write((ex) => send(ex).catch((e) => {
        // имя — под полем, текстом сервера (Г3·ош): занято, недопустимый знак, длина
        if (e && e.status === 400 && (e.code === "ugroup_name_taken" || (isObj(e.data) && e.data.reason))) { badName(str(e.message)); e.shown = true; }
        throw e;
      }), {
        place: (n) => { if (n && n.textContent && nameHint.classList.contains("gx-hint--bad") && n.textContent.indexOf(nameHint.textContent) >= 0) n = null; place(n); ok.disabled = false; },
        lock: (v) => { ok.disabled = !!v; },
        ok: (r) => { d.close(); K.toast(g ? t("ug.saved") : t("ug.created", { name }), "", "success"); K.loadAll(["ugroups", "people"]); if (shown.gid && shown.box && shown.box.isConnected) loadGroup(shown.gid, shown.box, shown.phone); else if (!g && r && isObj(r.ugroup)) openGroup(r.ugroup.id); },
        reload: () => { const f = groupOf(gid); if (f) st.ver = f.ver; place(null); kick(); } }).then((done) => { if (!done) ok.disabled = false; });
    }
    return d;
  }

  // ── Г5: «Удалить группу» ───────────────────────────────────────────────
  function delDialog(gid) {
    const g = groupOf(gid);
    if (!g) { K.toast(t("ug.gone"), "", "danger"); return; }
    const chgBox = el("div", {}, K.cfgChanges(null, { wait: true }));
    const err = el("div");
    err.hidden = true;
    const place = (n) => { err.replaceChildren(...(n ? [n] : [])); err.hidden = !n; };
    const btn = U.btn(t("ug.delBtn"), "dsoft", () => go(), { md: true, full: true });
    const d = K.openDialog({ icon: "trash-bin", title: t("ug.delT", { name: g.name }), size: "480px", blocks: [U.p(t("ug.delText")), chgBox, err, btn] });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
    Promise.all([K.API.ugroups.del(gid, { ver: g.ver }, true), K.API.ugroups.paths(gid).catch(() => null)]).then(([r, p]) => {
      chgBox.replaceChildren(K.cfgChanges(r && r.changes, { base: p ? arr(p.devices).filter(isObj) : null }));
    }, (e) => chgBox.replaceChildren(K.cfgChanges(null, { err: str(e && e.message) || t("ug.err") })));
    function go() {
      btn.disabled = true;
      write((ex) => K.API.ugroups.del(gid, Object.assign({ ver: g.ver }, ex)), {
        place: (n) => { place(n); btn.disabled = false; }, lock: (v) => { btn.disabled = !!v; },
        ok: () => { d.close(); K.toast(t("ug.deleted", { name: g.name }), "", "success"); K.loadAll(["ugroups", "people"]); if (shown.gid === gid) K.goNav("people", { tab: "pgroups" }); },
        reload: () => d.close() }).then((done) => { if (!done) btn.disabled = false; });
    }
    return d;
  }
  // «Выдать шаблон» группе — окно выдачи части «Шаблоны» с этой группой
  function issueTo(g) {
    K.loadPart("templates").then((pt) => pt.issuePick(["ugroup:" + g.id]), (e) => K.toast(t("err.pageLoadT"), str(e && e.message), "danger"));
  }

  // ── часть ──────────────────────────────────────────────────────────────
  function build(box, n, phone) {
    draft = draft && n && n.focus === draft.gid ? draft : null;
    if (n && n.focus && UG.test(n.focus)) { loadGroup(n.focus, box, phone); return; }
    ++seq;
    shown = { gid: null, phone, box };
    box.replaceChildren(K.blk(listCompute, listRender, { cls: "kk-stack" }));
  }
  K.part(ID, {
    build: (box, n) => build(box, n, false),
    phone: (box, n) => build(box, n, true),
    head: (n) => { const g = n && n.focus ? groupOf(n.focus) : null; return g ? { crumb: [t("n2.ppGroups")], title: g.name } : null; },
    phoneHead: (n) => {
      const g = n && n.focus ? groupOf(n.focus) : null;
      if (n && n.focus) return { back: { label: t("n2.ppGroups"), go: () => K.goNav("people", { tab: "pgroups" }) }, title: g ? g.name : t("n2.ppGroups") };
      return { back: { label: t("nav.people"), go: () => K.goNav("people", {}) }, title: t("ug.phTitle"), act: { label: t("ug.add"), icon: "plus", on: () => editDialog(null), tip: t("ug.newT") } };
    },
    edit: (gid) => editDialog(gid),
    create: () => editDialog(null),
    remove: (gid) => delDialog(gid),
    dirty: () => !!draft,
    discard: () => { draft = null; },
    leave: () => { seq += 1; shown = { gid: null, phone: false, box: null }; },
  });
})();
