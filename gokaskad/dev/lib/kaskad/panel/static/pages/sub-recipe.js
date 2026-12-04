/* Kaskad 3 — редактор рецепта подписки и «Как увидит приложение» (3.3.7.16 Ф9; Claude Design «Уровни и шаблоны» r2,
   кадры С1, С2, С3, С4, телефон С1; k3/handoff/briefs/CONTRACT-3316-cfg.md §6.2–§6.3; lib/kaskad/gw/subrecipe.py).
   Часть «sub-recipe» (K.part, грузит K.loadPart): её зовут вкладка «Подписка» окна «Как подключить…» (app.js, С4) и
   редактор шаблона pages/templates.js (Т3). Отдаёт:
     editor(o) — блок рецепта: название с числом знаков, строки по порядку (ручка и ↑ ↓ — как порядок выходов в группе,
       огонёк, протокол, адрес строки — выбор из пяти, корзина), «+ Протокол» (протокол можно повторить с другим
       адресом); ошибки сервера (400 field: sub.title, sub.rows + row, sub) — на месте поля (showError);
     app(o) — «Как увидит приложение»: название и строки подписки устройства по порядку (GET …/sub/plan: имена — как у
       приложения, ключей нет; справа — адрес строки моноширинным), пропущенные — пунктиром с причиной сервера
       («совпадает со строкой N», «адрес N не выдаётся…»), строки IPv6 — в конце («двойник строки N»); сворачивается;
       с черновиком рецепта — в его порядке; all — вкладка «Подписка» окна «Как подключить…»: строки всех устройств
       пользователя в порядке тела подписки, строки устройства окна отмечены «это устройство» (A5-1);
     openUser(uid, o) — окно «Подписка: <пользователь>» (С1): свой рецепт пользователя, запись PUT /api/gw/cfg/user/<id>
       {section: "sub", value: {own: рецепт}, ver}; 409 object_changed — сообщение и «Обновить».
   3.3.7.17 Ш7б (SPEC-R4 §4.1, §4.5; доска kaskad-mip r2, кадры Р1, Р2): адрес строки — main (как выдача пользователя),
   host (адрес для клиентов), n:<N> (адрес N — номера выдаваемых адресов из GET /api/gw/addresses), all, v6; пара
   «протокол × адрес» — одна. Образца имени строки нет (Сн6). Всё с сервера — textContent. */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const U = K.U, el = K.el, t = K.t, tn = K.tn, icon = K.icon;
  const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
  const arr = (x) => (Array.isArray(x) ? x : []);
  const str = (x) => (x === undefined || x === null ? "" : String(x));
  // протоколы подписки — как subrecipe.KINDS (model.SUB_KINDS + SUB_CONF_KINDS; тест сверяет), не больше MAX строк
  const SUB_KINDS = ["vless", "hy2", "awg3", "awg2", "awg1", "wg"];
  const MAX = 12, TITLE_MAX = 64;
  // огонёк строки по причине сервера (gw_sub.why.*): ключ не готов и нет доступа — внимание, остальное — серым
  const DOT = { off: "mute", no_access: "warn", not_ready: "warn", next_version: "mute", duplicate: "mute", limit: "mute", bad_row: "bad",
    // 3.3.7.17 (gw_sub.why.*, доска r2 Р2·стоп): адрес строки не взят — внимание; повтор, предел строк, нет IPv6 — серым
    addr_off: "warn", addr_gone: "warn", addr_none: "warn", tls_name: "warn", hy2_domain: "warn", pin_off: "warn", same_line: "mute", lines_max: "mute", no_v6: "mute", route_only: "mute" };
  const dotCls = (d) => (d === "on" || !d ? "gx-dot gx-dot--on" : "gx-dot lv-dot--" + d);
  const inb = (kind) => { const r = K.R.inbounds && K.R.inbounds.loaded ? arr(K.R.inbounds.data).find((x) => x && x.kind === kind) : null; return r || null; };
  const title = (kind) => { const r = inb(kind); return r && r.title ? str(r.title) : t("ibt." + kind); };
  const pdev = (id) => { const p = K.R.people && K.R.people.loaded ? K.R.people.data : null; return p ? arr(p.devices).find((x) => x && x.id === id) || null : null; };
  // причина сервера в заметке — с заглавной буквы (тексты gw_sub.why.* — строчные, для строк)
  const cap = (x) => (x ? x.charAt(0).toUpperCase() + x.slice(1) : x);
  const tlen = (s) => Array.from(str(s).normalize("NFC")).length;
  let SEQ = 0;
  // адрес строки рецепта (SPEC-R4 §4.1): строка без адреса (рецепт 3.3.7.16) — «как выдача»; токен — как прочитан
  const tokOf = (r) => (isObj(r) && typeof r.addr === "string" && r.addr ? r.addr : "main");
  const nOf = (tok) => (/^n:[1-9][0-9]{0,3}$/.test(tok) ? Number(tok.slice(2)) : 0);
  const low = (x) => (x ? x.charAt(0).toLowerCase() + x.slice(1) : x);
  // номера адресов (GET /api/gw/addresses): give — выдаваемые [{n, fam}] (их предлагает выбор), reg — номер → семейство
  // (весь реестр nums); null — ещё не прочитаны или сервер старше (тогда в выборе только main, host, all, v6 и
  // значение строки). Последний прочитанный — сразу, свежий — перерисовкой
  let NUMS = null;
  function numsOf(d) {
    const g = isObj(d) && isObj(d.give) ? arr(d.give.items).filter(isObj) : [], reg = {};
    arr(isObj(d) && isObj(d.nums) ? d.nums.items : []).filter(isObj).forEach((x) => { if (x.n) reg[x.n] = String(x.ip || "").indexOf(":") >= 0 ? 6 : 4; });
    g.forEach((x) => { if (x.n) reg[x.n] = x.fam === 6 ? 6 : 4; });
    return { give: g.filter((x) => x.n && x.acts !== false).map((x) => ({ n: Number(x.n), fam: x.fam === 6 ? 6 : 4 })).sort((a, b) => a.n - b.n), reg };
  }
  function loadNums(after) {
    const A = K.API && K.API.addresses;
    if (!A || typeof A.get !== "function") return;
    A.get().then((d) => { NUMS = numsOf(d); if (after) after(); }, () => {});
  }
  // подпись адреса строки: в выборе (с заглавной) и после протокола («VLESS · адрес 2»)
  function addrLabel(tok) {
    if (tok === "main" || tok === "host" || tok === "all" || tok === "v6") return t("sr.a." + tok);
    const n = nOf(tok);
    if (n && (!NUMS || NUMS.reg[n])) return t(NUMS && NUMS.reg[n] === 6 ? "sr.a.n6" : "sr.a.n", { n: K.fmtInt(n) });
    return t("sr.a.none", { tok: str(tok) });
  }
  const rowName = (kind, tok) => title(kind) + (tok === "main" ? "" : " · " + (tok === "v6" ? "IPv6" : low(addrLabel(tok))));
  // выбор адреса: как выдача, адрес для клиентов, выдаваемые адреса по номерам, все, IPv6; значение строки — всегда
  function addrOpts(cur) {
    const out = ["main", "host"].concat((NUMS ? NUMS.give : []).map((x) => "n:" + x.n), ["all", "v6"]);
    if (cur && out.indexOf(cur) < 0) out.splice(out.length - 2, 0, cur);
    return out.map((v) => ({ v, l: addrLabel(v) }));
  }
  // ошибка строки (С2): цвет — как на доске (color: var(--danger-text)), через CSSOM — атрибут style CSP не пускает
  const badNote = (text) => { const n = el("span", { class: "lv-rcp__w", role: "alert", text }); n.style.color = "var(--danger-text)"; return n; };

  // состояние строки без плана сервера: протокол не установлен или выключен — серым; у устройства нет доступа — внимание
  function localState(kind, dev) {
    const r = inb(kind);
    if (r && (!r.installed || !r.enabled)) return { dot: "mute", text: t("sr.why.off"), why: "off" };
    if (dev && Array.isArray(dev.access) && dev.access.indexOf(kind) < 0) return { dot: "warn", text: t("sr.why.noAccess"), why: "no_access" };
    return null;
  }

  // ── редактор рецепта ────────────────────────────────────────────────────
  // editor(o) или editor(host, o) — второй вид зовёт редактор шаблона pages/templates.js (В): блок встаёт в host.
  // o: {recipe: {title?, rows: [{kind, addr?}]}, rowState(kind, addr) → {dot, text} | null, onChange(рецепт для записи —
  // как get()), level — «template» у шаблона (огоньков сервера нет)}. -> {el, get, draft, changes, redraw, showError,
  // clearError}. Строка — {id, kind, addr}: id — ключ строки в списке (протокол может повториться)
  function editor(a, b) {
    const host = a && typeof a.appendChild === "function" ? a : null;
    const o = (host ? b : a) || {};
    let api = null;
    const rec = isObj(o.recipe) ? o.recipe : {};
    let RID = 0;
    const rid = () => "r" + ++RID;
    const pairs = (rows) => rows.map((r) => r.kind + "@" + r.addr);
    // строки как прочитаны: адрес — свой (Ш7б-мин), незнакомый протокол и повтор пары «протокол × адрес» — нет (как
    // subrecipe.read: duplicate)
    const st = { title: str(rec.title), rows: [], err: null };
    arr(rec.rows).filter((r) => isObj(r) && SUB_KINDS.indexOf(r.kind) >= 0).forEach((r) => {
      const x = { id: rid(), kind: r.kind, addr: tokOf(r) };
      if (pairs(st.rows).indexOf(x.kind + "@" + x.addr) < 0) st.rows.push(x);
    });
    const base = JSON.stringify([st.title, pairs(st.rows)]);
    const Kit = K.Kit, key = "sr:" + ++SEQ;
    const changed = () => { if (o.onChange) o.onChange(api.get()); };
    // название: число знаков живьём (длиннее 64 — красным; текст ошибки — с сервера при «Сохранить», С2)
    const len = el("span", { class: "lv-len" });
    const hint = el("span", { class: "gx-hint", text: t("sr.nameHint") });
    const titleErr = el("span", { class: "gx-hint gx-hint--bad lv-err", role: "alert", hidden: true });
    const titleIn = U.input({ aria: t("sr.name"), value: st.title, onInput: (v) => { st.title = v; if (st.err && st.err.field === "sub.title") setErr(null); drawLen(); changed(); } });
    const drawLen = () => { const n = tlen(st.title); len.textContent = t("fmt.srLen", { n: K.fmtInt(n), max: K.fmtInt(TITLE_MAX) }); len.classList.toggle("is-bad", n > TITLE_MAX); };
    const nameField = el("label", { class: "gx-field" }, el("span", { class: "gx-field__l gx-field__l--split" }, el("span", { text: t("sr.name") }), len), titleIn, hint, titleErr);
    const cnt = el("span", { class: "gx-opt" });
    const ul = el("ul", { class: "lv-rcp", "data-ord-sec": "rcp", "aria-label": t("sr.rows") });
    const empty = el("p", { class: "gx-hint", text: t("sr.none"), hidden: true });
    // шапка столбцов (Р1): «Протокол · Адрес» — над строками, на телефоне нет (адрес — второй строкой)
    const colH = el("div", { class: "lv-rcp__h", "aria-hidden": "true" }, el("span", { text: t("sr.colP") }), el("span", { text: t("sr.colA") }));
    const wrap = el("div", {}, colH, ul, empty);
    const gen = el("div", { hidden: true });
    // свободный адрес протокола k: первый из выбора, которого у k ещё нет (повтор пары — отказ сервера gw_sub.err.dup)
    const freeAddr = (k) => { const used = st.rows.filter((r) => r.kind === k).map((r) => r.addr); const f = addrOpts("").find((x) => used.indexOf(x.v) < 0); return f ? f.v : ""; };
    const addBtn = U.btn(t("sr.add"), "tertiary", (ev, b) => {
      const items = SUB_KINDS.map((k) => { const has = st.rows.some((r) => r.kind === k); return { label: title(k), dis: !freeAddr(k), k: has ? t("sr.inRecipe") : "", on: () => { addKind(k); } }; });
      K.openMenu(b, items, { label: t("sr.add") });
    }, { icon: "plus", md: true });   // обычная кнопка, значок 16 — как на доске r2 (40; телефон — 44, С1 телефон)
    addBtn.setAttribute("aria-haspopup", "menu");
    const add = el("div", { class: "lv-rcp__add" }, addBtn, el("span", { class: "gx-hint", text: t("sr.addHint") }));
    const rowsField = el("div", { class: "gx-field" }, el("span", { class: "gx-field__l gx-field__l--split" }, el("span", { text: t("sr.rows") }), cnt), wrap, add, gen);
    const node = el("div", { class: "lv-sub__main" }, nameField, rowsField);
    function setErr(e) {
      st.err = e;
      const f = e ? e.field : "";
      titleErr.hidden = f !== "sub.title";
      hint.hidden = !titleErr.hidden;
      titleIn.setAttribute("aria-invalid", f === "sub.title" ? "true" : "false");
      titleErr.replaceChildren(...(f === "sub.title" ? [icon("circle-exclamation", 14), el("span", { text: e.text })] : []));
      gen.hidden = !(e && f !== "sub.title" && !(f === "sub.rows" && e.row));
      gen.replaceChildren(...(gen.hidden ? [] : [U.al("danger", e.text, "")]));
      draw();
    }
    // кнопка в строке id (id — «r» и число: в селекторе только буквы и цифры)
    const esc = (v) => (typeof CSS !== "undefined" && CSS.escape ? CSS.escape(String(v)) : String(v).replace(/["\\]/g, "\\$&"));
    const inRow = (id, sel) => { const r = ul.querySelector('[data-ord-row="' + esc(id) + '"]'); return r ? r.querySelector(sel) : null; };
    const rowOf = (id) => st.rows.find((r) => r.id === id) || null;
    function addKind(k) {
      const a = freeAddr(k);
      if (!a || st.rows.length >= MAX) return;
      const x = { id: rid(), kind: k, addr: a };
      st.rows.push(x);
      if (st.err && st.err.field !== "sub.title") setErr(null); else draw();
      changed();
      const b = inRow(x.id, ".lv-rcp__x");
      if (b) b.focus();
    }
    function setAddr(i, v) {
      st.rows = st.rows.map((r, n) => (n === i ? Object.assign({}, r, { addr: v }) : r));
      if (st.err && st.err.field === "sub.rows") setErr(null); else draw();
      changed();
      const s = inRow(st.rows[i].id, "select");
      if (s) s.focus();
    }
    function move(i, dir) {
      const j = i + dir;
      if (j < 0 || j >= st.rows.length) return;
      const r = st.rows.slice(), x = r[i];
      r[i] = r[j];
      r[j] = x;
      st.rows = r;
      draw();
      changed();
      // фокус остаётся на той же стрелке строки; дошла до края (стрелка неактивна) — на другую
      const b = inRow(x.id, dir < 0 ? ".lv-up" : ".lv-dn");
      if (b && !b.disabled) b.focus(); else { const g = inRow(x.id, dir < 0 ? ".lv-dn" : ".lv-up"); if (g) g.focus(); }
    }
    function remove(i) {
      st.rows = st.rows.filter((_x, n) => n !== i);
      if (st.err && st.err.row) setErr(null); else draw();
      changed();
      const next = ul.querySelectorAll(".lv-rcp__x")[Math.min(i, st.rows.length - 1)];
      (next || addBtn).focus();
    }
    function draw() {
      const n = st.rows.length, lifted = Kit && Kit.orderLifted ? Kit.orderLifted(key) : null;
      cnt.textContent = t("sr.count", { n: K.fmtInt(n), max: K.fmtInt(MAX) });
      ul.replaceChildren(...st.rows.map((r, i) => {
        const s = o.rowState ? o.rowState(r.kind, r.addr) : null, bad = !!(st.err && st.err.field === "sub.rows" && st.err.row === i + 1);
        const nm = title(r.kind), full = rowName(r.kind, r.addr), why = s && s.text ? s.text : "";   // full — в подписях кнопок: протокол повторяется
        const grip = Kit && Kit.orderGrip ? Kit.orderGrip({ key: r.id, name: full, pressed: lifted === r.id }) : el("span", { class: "gx-grip", "aria-hidden": "true" }, icon("grip", 16));
        // адрес строки (Р1): выбор из пяти; причина огонька — подсказкой огонька (на доске текста в строке нет: причина —
        // в «Как увидит приложение» рядом)
        const sel = U.select(addrOpts(r.addr), r.addr, (v) => setAddr(i, v), { aria: t("sr.colA") + ": " + full });
        sel.classList.add("lv-rcp__as");
        if (bad) sel.setAttribute("aria-invalid", "true");
        return el("li", { class: "lv-rcp__r" + (bad ? " is-bad" : "") + (lifted === r.id ? " is-lifted" : ""), "data-ord-row": r.id }, grip,
          U.btn("", "ghost", () => move(i, -1), { icon: "arrow-up-from-line", isz: 16, cls: "ga-btn--xs lv-up", aria: t("sr.up", { name: full }), dis: i === 0 }),
          U.btn("", "ghost", () => move(i, 1), { icon: "arrow-down-to-line", isz: 16, cls: "ga-btn--xs lv-dn", aria: t("sr.down", { name: full }), dis: i === n - 1 }),
          el("i", { class: bad ? "gx-dot lv-dot--bad" : dotCls(s && s.dot), title: why || null, role: why ? "img" : null, "aria-label": why || null }),
          el("span", { class: "lv-rcp__b" }, el("span", { class: "lv-rcp__n", text: nm, title: nm })), sel,
          U.btn("", "ghost", () => remove(i), { icon: "trash-bin", isz: 16, cls: "ga-btn--xs lv-rcp__x", aria: t("sr.del", { name: full }) }),
          bad ? badNote(st.err.text) : null);
      }));
      empty.hidden = n > 0;
      colH.hidden = !n;
      addBtn.disabled = n >= MAX || SUB_KINDS.every((k) => !freeAddr(k));
    }
    if (Kit && Kit.orderList) {
      const model = () => ({ sections: [{ id: "rcp", mode: "free", items: st.rows.map((x) => x.id) }] });
      Kit.orderList({ root: wrap, key, model, name: (id) => { const x = rowOf(id); return x ? rowName(x.kind, x.addr) : ""; }, where: () => t("sr.where"),
        onMove: (from, to, how) => {
          const r = Kit.orderMove(model(), from, to);
          if (!r.ok) return;
          st.rows = r.model.sections[0].items.map(rowOf).filter(Boolean);
          draw();
          changed();
          if (how === "key") { const g = ul.querySelector('[data-ord-grip="' + CSS.escape(Kit.orderLifted(key) || "") + '"]'); if (g) g.focus(); }
        },
        snapshot: () => st.rows.slice(), restore: (snap) => { if (Array.isArray(snap)) { st.rows = snap; draw(); changed(); } } });
    }
    drawLen();
    draw();
    loadNums(() => { if (node.isConnected !== false) draw(); });
    api = {
      el: node,
      // рецепт для записи (subrecipe.validate): адрес строки — как выбран (или как прочитан), название — если есть
      get: () => { const out = { v: 1, rows: st.rows.map((r) => ({ kind: r.kind, addr: r.addr })) }; const tt = st.title.trim(); if (tt) out.title = tt; return out; },
      draft: () => ({ title: st.title.trim(), rows: st.rows.map((r) => ({ kind: r.kind, addr: r.addr })) }),
      changes: () => { const [bt, br] = JSON.parse(base); return (st.title.trim() !== str(bt).trim() ? 1 : 0) + (JSON.stringify(pairs(st.rows)) !== JSON.stringify(br) ? 1 : 0); },
      redraw: draw,
      // ошибка сервера — на месте поля: true, если поставлена (400 field sub.title / sub.rows / sub)
      showError(e) {
        const d = e && isObj(e.data) ? e.data : null, f = d ? str(d.field) : "";
        if (!(e && e.status === 400 && (f === "sub.title" || f === "sub.rows" || f === "sub"))) return false;
        setErr({ field: f, row: Number(d.row) || 0, text: str(e.message) });
        if (f === "sub.title") titleIn.focus();
        return true;
      },
      clearError: () => setErr(null),
    };
    if (host) host.replaceChildren(node);
    return api;
  }

  // ── «Как увидит приложение» ─────────────────────────────────────────────
  // строки устройства d плана (userpage.sub_plan) по строкам рецепта: действующие — именем, как у приложения, и адресом
  // справа; пропущенные — с причиной сервера (повтор — «совпадает со строкой N»; строка ушла на адрес по выдаче и
  // повторила другую — первопричина, «адрес N не выдаётся…»); причины строки без своей строки тела (двойник не вышел,
  // часть строк не вошла) — остановкой ниже; строки «как без рецепта» (fallback) — серым; затем IPv6 — «двойник строки
  // N». Черновик рецепта пользователя (С1) меняет строки устройства, если они не со своего уровня устройства (ссылка
  // устройства на шаблон — Сн7): строки — в его порядке, добавленные — «появится после сохранения» или причина
  // (протокол выключен, нет доступа); без строк — строки возьмёт уровень выше. Название — от пользователя: черновика — у
  // всех устройств.
  // how строки тела (SPEC-R4 §4.5): main | host | n | all | v6 | twin; сервер старше (без addr) — IPv6 = двойник
  const lineHow = (x) => (isObj(x.addr) && x.addr.how ? String(x.addr.how) : x.ipv6 ? "twin" : "main");
  const howOf = (tok) => (nOf(tok) ? "n" : tok === "host" || tok === "all" || tok === "v6" ? tok : "main");
  // адрес строки справа: IPv4, [IPv6] или имя адреса для клиентов (под маской режима стрима: ip и host — в HKEYS)
  const addrText = (x) => { const a = isObj(x.addr) ? x.addr : null; if (!a) return ""; if (a.ip) return a.fam === 6 ? "[" + str(a.ip) + "]" : str(a.ip); return str(a.host); };
  // строки тела → строки рецепта: у строки плана номера строки нет — по протоколу и адресу (порядок тела — порядок
  // строк; пара «протокол × адрес» одна, «адрес N» — одна строка, ушедшая на адрес по выдаче — с причиной)
  function rowLines(rows, body) {
    const used = new Set(), of = new Map();
    rows.forEach((r) => {
      if (r.ok === false) return;
      const tok = tokOf(r), how = howOf(tok), n = nOf(tok);
      const mine = (x) => !used.has(x) && x.kind === r.kind && lineHow(x) === how;
      let got;
      if (how === "n") {
        const x = body.find((y) => mine(y) && !(isObj(y.addr) && y.addr.why) && Number(isObj(y.addr) ? y.addr.n : 0) === n) || body.find((y) => mine(y) && isObj(y.addr) && y.addr.why);
        got = x ? [x] : [];
      } else got = body.filter(mine);
      got.forEach((x) => used.add(x));
      of.set(r, got);
    });
    return { of, used };
  }
  // причины двойника IPv6 (SPEC-R4 §4.3): строка без своей строки тела называется «… · IPv6»
  const TWIN_WHY = { no_v6: 1, tls_name: 1, hy2_domain: 1, route_only: 1, v6_kind: 1 };
  function appLines(plan, d, draft) {
    const lines = arr(plan && plan.lines).filter((x) => isObj(x) && x.device === d.id);
    const body = lines.filter((x) => lineHow(x) !== "twin"), twins = lines.filter((x) => lineHow(x) === "twin");
    const pr = arr(d.rows).filter(isObj), map = rowLines(pr, body), out = [], notes = [];
    const lv = (arr(d.from).find(isObj) || {}).level;
    let want = null;
    if (draft && lv !== "device") {
      if (draft.rows.length) want = draft.rows.map((r) => (isObj(r) ? { kind: str(r.kind), addr: tokOf(r) } : { kind: str(r), addr: "main" }));
      else if (lv === "user") return { out, notes: [t("sr.upAfter")] };
    }
    const mine = !!want, fb = !mine && !!d.fallback, dev = pdev(d.id);
    const noteOf = (r, why) => { const x = arr(r && r.notes).find((y) => isObj(y) && y.why === why); return x ? str(x.text) : ""; };
    const okLine = (x, r) => ({ name: str(x.name) || title(x.kind), kind: x.kind, a: addrText(x), dot: fb ? "mute" : "on", row: r,
      why: fb ? t("sr.asNoRecipe") : isObj(x.addr) && x.addr.why ? noteOf(r, x.addr.why) : "" });
    const fromRow = (r) => {
      const tok = tokOf(r), nm = rowName(r.kind, tok), got = map.of.get(r) || [];
      if (r.ok === false) {
        const first = arr(r.notes).find((y) => isObj(y) && y.text);
        out.push({ name: nm, kind: r.kind, skip: true, why: first ? str(first.text) : str(r.text), dot: DOT[first ? first.why : r.why] || DOT[r.why] || "mute" });
        return;
      }
      if (!got.length) { out.push({ name: nm, kind: r.kind, skip: true, why: t("sr.why.notReady"), dot: "warn" }); return; }
      got.forEach((x) => out.push(okLine(x, r)));
      const said = new Set(got.map((x) => (isObj(x.addr) ? x.addr.why : null)).filter(Boolean));
      arr(r.notes).filter((y) => isObj(y) && y.why && y.text && !said.has(y.why)).forEach((y) => {
        said.add(y.why);
        out.push({ name: TWIN_WHY[y.why] ? title(r.kind) + " · IPv6" : nm, kind: r.kind, skip: true, why: str(y.text), dot: DOT[y.why] || "mute", note: true });
      });
    };
    if (mine) {
      want.forEach((w) => {
        const r = pr.find((x) => x.kind === w.kind && tokOf(x) === w.addr);
        if (r) { fromRow(r); return; }
        const s = localState(w.kind, dev), nm = rowName(w.kind, w.addr);
        out.push(s ? { name: nm, kind: w.kind, skip: true, why: s.text, dot: s.dot } : { name: nm, kind: w.kind, why: t("sr.afterSave"), dot: "mute" });
      });
    } else {
      pr.forEach(fromRow);
      arr(d.skipped).filter(isObj).forEach((s) => {
        if (s.n) out.push({ name: t("sr.rowN", { n: K.fmtInt(s.n) }), skip: true, why: str(s.text), dot: DOT[s.why] || "mute" });
        else if (s.text) notes.push(cap(str(s.text)));
      });
      body.filter((x) => !map.used.has(x)).forEach((x) => out.push(okLine(x, null)));
    }
    // «двойник строки N» — только когда есть пропущенные строки (номера идут мимо них, С3); без пропусков пары видны и так.
    // Двойник — у строки рецепта того же протокола (первой без двойника); с черновиком — только у его строк
    const ok = out.filter((x) => !x.skip), twin = ok.length < out.length, taken = new Set();
    twins.forEach((x) => {
      const i = ok.findIndex((y) => y.kind === x.kind && !taken.has(y.row || y));
      if (mine && i < 0) return;
      if (i >= 0) taken.add(ok[i].row || ok[i]);
      out.push({ name: str(x.name), kind: x.kind, a: addrText(x), v6: true, why: twin && i >= 0 ? t("sr.twin", { n: K.fmtInt(i + 1) }) : "", dot: fb ? "mute" : "on" });
    });
    return { out, notes, own: draft && lv === "device" ? d.tpl : null };
  }
  // вкладка «Подписка» окна «Как подключить…» (A5-1): ссылка одна на все устройства пользователя — приложение получит
  // строки каждого в порядке тела подписки (plan.lines); строки устройства окна (d) отмечены, число — всех строк.
  // Пропущенные строки рецепта этого устройства — после строк тела, с причиной сервера (как в С4). Как в appLines:
  // вид двойника — только у двойника (lineHow; строка IPv6-адреса — своя строка), строки устройства без рецепта —
  // с «строки как без рецепта» (двойник — без неё)
  function allLines(plan, d) {
    const fb = new Set(arr(plan && plan.devices).filter((x) => isObj(x) && x.fallback).map((x) => x.id));
    const out = arr(plan && plan.lines).filter(isObj).map((x) => {
      const tw = lineHow(x) === "twin", off = fb.has(x.device);
      return { name: str(x.name) || title(x.kind), kind: x.kind, a: addrText(x), v6: tw, dot: off ? "mute" : "on",
        why: off && !tw ? t("sr.asNoRecipe") : "", mine: !!d && x.device === d.id };
    });
    const own = d ? appLines(plan, d, null) : { out: [], notes: [] };
    own.out.filter((x) => x.skip).forEach((x) => out.push(Object.assign({}, x, { mine: true })));
    return { out, notes: own.notes, own: null };
  }
  // o: {plan, dev — id устройства, pick — выбор устройства (С1), closed — свёрнуто (телефон), draft() — черновик
  // {title, rows, upTitle} (С1: строки в его порядке), onDev(id), all — строки всех устройств (вкладка «Подписка»)}
  function app(o = {}) {
    const st = { plan: o.plan, dev: o.dev, closed: !!o.closed, all: !!o.all };
    const root = el("div", { class: "lv-app" + (st.closed ? " is-closed" : "") });
    function draw() {
      const devs = arr(st.plan && st.plan.devices).filter(isObj);
      const d = devs.find((x) => x.id === st.dev) || (st.all ? null : devs[0]) || null;
      const draft = o.draft ? o.draft() : null;
      const res = st.all ? allLines(st.plan, d) : d ? appLines(st.plan, d, draft) : { out: [], notes: [] };
      const n = res.out.filter((x) => !x.skip).length;
      root.classList.toggle("is-closed", st.closed);
      const head = el("button", { type: "button", class: "lv-app__h", "aria-expanded": String(!st.closed), onclick: () => { st.closed = !st.closed; st.manual = true; root.classList.toggle("is-closed", st.closed); head.setAttribute("aria-expanded", String(!st.closed)); } },
        // r3 п. 16: число строк — отдельной меткой справа от заголовка, только у свёрнутого (levels.css lv-app__sum)
        icon("smartphone", 16), el("span", { text: t("sr.app") }), el("span", { class: "lv-app__sum", text: tn("sr.appN", n) }), icon("chevron-down", 16));
      const user = st.plan && isObj(st.plan.user) ? st.plan.user : {};
      const ttl = (draft ? draft.title || str(draft.upTitle) : str(st.plan && st.plan.title)) || t("fmt.srDefTitle", { name: str(user.name) });
      const kids = [head];
      if (o.pick && devs.length > 1) kids.push(U.select(devs.map((x) => { const pd = pdev(x.id); return { v: x.id, l: str(x.name) + (pd && pd.platform !== "other" ? " · " + t("plat." + pd.platform) : "") }; }), d ? d.id : "", (v) => { st.dev = v; draw(); if (o.onDev) o.onDev(v); }, { aria: t("sr.appDev") }));
      kids.push(el("div", { class: "lv-app__ttl" }, el("b", { text: ttl, title: ttl }), el("span", { text: t("sr.ttl") })));
      // устройство со своей ссылкой на шаблон (С3): черновик пользователя его не меняет — шапка с шаблоном и пояснение
      if (d && (o.devHead || res.own)) kids.push(el("div", { class: "lv-app__dev" }, icon("smartphone", 14),
        document.createTextNode(str(d.name) + (isObj(res.own) ? " · " + t("sr.devTpl", { name: str(res.own.name || res.own.id) }) : ""))));
      if (res.own) res.notes.unshift(t("sr.devOwn"));
      res.notes.forEach((x) => kids.push(el("p", { class: "lv-app__note", text: x })));
      if (st.all ? !devs.length : !d) kids.push(el("p", { class: "lv-app__note", text: t("sr.noDevs") }));
      else kids.push(el("ol", { class: "lv-app__ls" }, res.out.map((x) => el("li", { class: "lv-app__l" + (x.skip ? " is-skip" : "") + (x.v6 ? " lv-app__l--v6" : "") + (x.mine ? " is-mine" : "") },
        el("i", { class: dotCls(x.dot) }), el("span", { class: "lv-app__n", text: x.name }), x.a ? el("span", { class: "lv-app__a", text: x.a }) : null,
        x.why ? el("span", { class: "lv-app__why", text: x.why }) : null, x.mine ? el("span", { class: "lv-app__why lv-app__me", text: t("sr.thisDev") }) : null))));
      kids.push(el("p", { class: "lv-app__note", text: t("sr.appNote") }));
      root.replaceChildren(...kids);
    }
    draw();
    // fold(true) — свернуть (вкладка «Подписка»: окно на 1440×900 не прокручивается — раскрывает человек); после того
    // как человек сам раскрыл или свернул, не трогает
    const fold = (on) => { if (st.manual || st.closed === !!on) return; st.closed = !!on; draw(); };
    return { el: root, set: (plan) => { st.plan = plan; draw(); }, redraw: draw, dev: () => st.dev, fold };
  }

  // ── С1: окно «Подписка: <пользователь>» ─────────────────────────────────
  // o: {onSaved()}. Черновик — рецепт, который действует у пользователя (свой, шаблона или с уровня выше): «Сохранить»
  // делает его своим. -> Promise<bool сохранено>
  function openUser(uid, o = {}) {
    const people = K.R.people && K.R.people.loaded ? K.R.people.data : null;
    const u = people ? arr(people.users).find((x) => x && x.id === uid) : null;
    if (!u) return Promise.resolve(false);
    return new Promise((resolve) => {
      let done = false, ed = null, ap = null, c = null, plan = null, mine = 0;
      const fin = (v) => { if (done) return; done = true; resolve(v); };
      const body = el("div", { class: "lv-subw" }, U.skel(4));
      const stale = el("div", { hidden: true });
      const dirty = el("span", { class: "gx-dirty", hidden: true });
      const devs = arr(u.devices);
      const d = K.openDialog({ title: t("sr.title", { name: u.name }), sub: tn("pp.devCount", devs.length), icon: "qr-code", size: "1060px", onClose: () => fin(false), blocks: [stale, body] });
      const save = U.btn(t("c.save"), "primary", () => doSave(), { md: true });
      d.setFoot([dirty, U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), save]);
      const subLine = (s) => {
        const src = isObj(s) && s.src === "own" && arr(s.from)[0] && s.from[0].level === "user" ? t("sr.srcOwn")
          : isObj(s) && s.src === "tpl" && arr(s.from)[0] && s.from[0].level === "user" ? t("sr.srcTpl", { name: str(s.tpl && (s.tpl.name || s.tpl.id)) }) : t("sr.srcUp");
        return devs.length ? t("fmt.srSub", { src, devs: tn("pp.devCount", devs.length), names: devs.map((x) => x.name).join(", ") }) : t("sr.subNone", { src });
      };
      const sync = () => {
        const n = ed ? ed.changes() : 0;
        save.disabled = !n;
        dirty.hidden = !n || !K.isPhone();
        dirty.textContent = t("sr.dirty", { n: K.fmtInt(n) });
        if (ap) ap.redraw();
      };
      function load() {
        const my = ++mine;
        stale.hidden = true;
        Promise.all([K.API.cfg.get("user", uid), K.API.sub.plan(uid)]).then(([cc, pl]) => {
          if (my !== mine || !d.el.isConnected) return;
          c = cc; plan = pl;
          const s = isObj(c && c.sub) ? c.sub : {};
          const val = isObj(s.value) ? s.value : {};
          const tt = isObj(s.title) ? s.title : {};
          // черновик — то, что действует: название и строки (свои, шаблона или с уровня выше); «Сохранить» делает их
          // своими. Пустое название — название уровня выше (наследуется отдельно от строк), если оно пришло не от пользователя
          const atUser = (arr(tt.from).find(isObj) || {}).level === "user";
          const upTitle = tt.value && !atUser ? str(tt.value) : "";
          const sb = d.box.querySelector(".gx-sheet__sub");
          if (sb) sb.textContent = subLine(s);
          const firstDev = (arr(plan && plan.devices).find((x) => isObj(x)) || {}).id || "";
          let dev = firstDev;
          // огонёк строки — по выбранному устройству: причина сервера, иначе своя (протокол выключен, нет доступа); у
          // устройства со своей ссылкой на шаблон строки сервера — шаблона, не этого рецепта
          const rowState = (kind, addr) => {
            const pd = arr(plan && plan.devices).find((x) => isObj(x) && x.id === (ap ? ap.dev() : dev));
            const own = pd && (arr(pd.from).find(isObj) || {}).level === "device";
            const r = pd && !own ? arr(pd.rows).find((x) => isObj(x) && x.kind === kind && tokOf(x) === (addr || "main")) : null;
            // повтор другой строки (same_line) без заметок — строка верна, приложение получит тот же адрес строкой выше:
            // огонёк зелёный (доска r2 Р1), причина — подсказкой. С заметкой (адрес строки не выдаётся — запасной путь
            // совпал со строкой выше) — огонёк и текст по заметке, как в «Как увидит приложение» (REV-3317-Sh7b С-1)
            const nt = r ? arr(r.notes).find((y) => isObj(y) && y.text) : null;
            if (r && r.why === "same_line" && !nt) return { dot: "on", text: str(r.text) };
            if (r && !r.ok) return { dot: DOT[nt ? nt.why : r.why] || DOT[r.why] || "mute", text: nt ? str(nt.text) : str(r.text) };
            const local = devs.find((x) => x.id === (ap ? ap.dev() : dev));
            return r ? null : localState(kind, local);
          };
          ed = editor({ recipe: { title: str(tt.value), rows: arr(val.rows) }, rowState, onChange: sync });
          ap = app({ plan, dev, pick: true, closed: K.isPhone(), draft: () => Object.assign(ed.draft(), { upTitle }), onDev: (v) => { dev = v; ed.redraw(); } });
          // повтор строки (same_line) — не потеря: в счёт «приложение не получит» не входит (доска r2 Р1); входит, если
          // первая заметка строки (по ней огонёк) — «внимание» (адрес строки не выдаётся: огонёк строки тоже внимание, REV-3317-Sh7b С-1)
          const lost = (x) => x.why !== "same_line" || DOT[(arr(x.notes).find((y) => isObj(y) && y.text) || {}).why] === "warn";
          const skipped = () => { const pd = arr(plan && plan.devices).find((x) => isObj(x) && x.id === ap.dev()); return pd ? arr(pd.rows).filter((x) => isObj(x) && !x.ok && lost(x)).length + arr(pd.skipped).filter((x) => isObj(x) && x.n).length : 0; };
          const warnN = skipped();
          body.replaceChildren(...[warnN ? U.al("warning", tn("sr.skipWarn", warnN), t("sr.skipWarnT"), { row: true }) : null, el("div", { class: "lv-sub" }, ed.el, ap.el)].filter(Boolean));
          sync();
        }, (e) => {
          if (my !== mine || !d.el.isConnected) return;
          body.replaceChildren(U.al("danger", t("err.loadFailed"), str(e && e.message), { btns: [U.btn(t("c.retry"), "tertiary", load, { icon: "arrow-rotate-right" })] }));
          save.disabled = true;
        });
      }
      async function doSave() {
        if (!ed || !c) return;
        save.disabled = true;
        save.setAttribute("aria-busy", "true");
        try {
          await K.API.cfg.put("user", uid, { section: "sub", value: { own: ed.get() }, ver: c.sub && c.sub.ver });
          K.toast(t("c.saved"), "", "success");
          K.loadAll(["people"]);
          fin(true);
          d.close();
          if (o.onSaved) o.onSaved();
        } catch (e) {
          save.removeAttribute("aria-busy");
          save.disabled = false;
          if (e && e.status === 409 && e.code === "object_changed") {
            stale.hidden = false;
            stale.replaceChildren(U.al("warning", "", t("sr.stale"), { btns: [U.btn(t("c.refresh"), "tertiary", load, { icon: "arrow-rotate-right" })] }));
            return;
          }
          if (ed.showError(e)) return;
          stale.hidden = false;
          stale.replaceChildren(U.al("danger", t("sr.saveFail"), str(e && e.message)));
        }
      }
      load();
    });
  }

  K.part("sub-recipe", {
    build(root, o) { editor(root, o || {}); },
    editor, app, openUser, KINDS: SUB_KINDS.slice(), MAX,
  });
})();
