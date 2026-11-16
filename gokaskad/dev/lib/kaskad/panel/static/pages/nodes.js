/* Kaskad NODE-W1 — окно «Добавить ноду выхода» (SPEC-exit-node-web-manual-2026-11-12, W2.0 — три шага, W3). Часть ядра:
   K.loadPart("nodes") грузит pages/nodes-i18n-ru.js (+ -en.js) и этот файл; он регистрирует часть через K.part().
   Структура и тексты — по макету Claude Design «Kaskad Нода выхода — Чёрный» (кадры Н-1…Н-9); вид — целиком панели
   (решение координатора 12.11): окно как «Добавить ключ» (openDialog md, значок в шапке, адрес ноды — подзаголовком),
   шаги — gx-steps (как «Домен и сайт»), поля, переключатели, таблица «подпись — значение», списки, плашки — компоненты
   панели. Своё — только кольцо хода (gx-nring в components.css: тонкая линия, акцент панели).

   Шаги:
   1 «Подключение» (Н-1…Н-4) — адрес; порт SSH и вход ключом — под «Другой способ». «Дальше» → POST /api/gw/nodes/add →
     сервер читает ключ хоста → на том же экране отпечаток и «Совпадает» / «Отмена»; поле пароля — только после
     «Совпадает» (сервер и процесс сессии пароль раньше не берут). Пароль уходит строкой «sid\nпароль»
     (POST …/add/password, text/plain), поле очищается сразу. «Изменить» у адреса — отмена сессии и снова адрес.
     NODE-RETAKE: нода подключена к другому Kaskad (проба сказала) — на том же экране вопрос «Забрать её?» (шаг сессии
     retake): «Забрать ноду» / «Отмена».
   2 «Что ставим» (Н-5…Н-7) — «Нода проверена: …» (или отказ с кодом на её месте и «Проверить снова»), продукт —
     один из трёх (goAmnezia Pro, goVLESS, оба; выбраны оба — владелец 14.11) с числом выходов, сводка настроек и «Настроить», условия галочкой,
     одна кнопка «Поставить N выходов» (она же подтверждение). «Назад» — отмена сессии и снова шаг 1. Продукт уже стоит
     (U2, Н-65) — ещё вариант «Взять выходы с установленного» ({take: true}): без установки, условий и настроек.
   3 «Установка» (Н-8, Н-9) — кольцо из 5 этапов с этапом и «N из 5» в центре, шутливая строка этапа и мелкая строка
     факта и времени; выходы ноды со своим состоянием; ошибка — причина с кодом и кнопка; в конце — «Показать доступ»
     один раз.

   Данные: состояние сессии (POST …/add/state {sid, since} — сервер ждёт смены до 4 с), после «started» — GET /api/gw/nodes
   (ring: stage 1–5, stage_part, fact, error), состояние выходов — ресурс exits панели. Закрыть окно или вкладку до
   «Поставить» — отмена (keepalive-запрос); после — установка идёт службой. Атрибутов style нет (CSP).

   Одно окно на панель и мастер (NODE-WZ): «Поставить выход на свой сервер» этапа «Выходы» мастера открывает это же окно
   (window.KaskadNodeAdd.open(host, o); o — {resume} или {again: {host, port}}: «Проверить снова» ноды с отказом, Н-99). У хозяина — только компоненты, слой окна, API и данные; панель — host из K ниже,
   мастер — setup/nodes-host.js (те же компоненты панели, классы gx- и ga-btn из components.css) и setup.js (/api/setup/ux/nodes…):
     {el, t, tn, U, icon, isPhone, fmtDur, openDialog, api: {list, add, state, answer, password, cancel, retry?, access?},
      exits() -> строки выходов {id, name, usable}, loadExits() -> Promise, groups() -> [{v, l}], onClosed()}
   Нет api.retry — без «Проверить снова»; нет api.access (мастер: входы продуктов — секреты, их показывает панель) —
   вместо «Показать доступ» строка, где он (nw.accessPanel). */
"use strict";

(() => {
  let H = null, el = null, t = null, U = null, N = null;              // хозяин открытого окна (окно — одно за раз)
  const arr = (v) => (Array.isArray(v) ? v : []);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const FINAL = ["started", "refused", "cancelled", "failed", "lost"];
  const JOKES = { 1: ["nw.j1a", "nw.j1b", "nw.j1c"], 2: ["nw.j2a", "nw.j2b", "nw.j2c"], 3: ["nw.j3a", "nw.j3b", "nw.j3c"],
    4: ["nw.j4a", "nw.j4b"], 5: ["nw.j5a", "nw.j5b"] };
  const TITLE = { goamnezia: "goAmnezia Pro", govless: "goVLESS" };
  const CMD = { goamnezia: "goamnezia", govless: "govless" };                         // меню продукта на ноде (по SSH, root)
  const PICKS = [{ id: "ga", p: ["goamnezia"], name: "goAmnezia Pro" }, { id: "gv", p: ["govless"], name: "goVLESS" }, { id: "both", p: ["goamnezia", "govless"], t: "nw.pBoth" }];
  // Что выбрано, пока человек не выбрал сам: оба продукта (владелец 14.11 — мастер обещает «Kaskad сам поставит
  // goAmnezia Pro и goVLESS», а окно ставило один goAmnezia Pro); один из них на ноде уже стоит — тот, которого нет.
  // have — версии продуктов на ноде по пробе ({} — пробы ещё нет); null — ставить нечего (стоят оба)
  const PICK_FIRST = ["both", "ga", "gv"];
  const freePick = (have) => PICK_FIRST.map((id) => PICKS.find((p) => p.id === id)).find((p) => p.p.every((id) => !(have || {})[id])) || null;
  const freeProducts = (have) => { const p = freePick(have); return p ? p.p.slice() : []; };
  const GA_MODE = { lite: "nw.ga.lite", lite_site: "nw.ga.lite_site", pro: "nw.ga.pro" };
  const GV_MODE = { pro: "nw.gv.pro", lite: "nw.gv.lite" };
  const STAGE = [null, "nw.st1", "nw.st2", "nw.st3", "nw.st4", "nw.st5"];          // кольцо «Ход»: этапы 1–5 (web.stage)
  const NODE_SETTLE_MS = 180000;                     // Н-101: после «Готово» выходы, что ещё проверяются, ждём не дольше
  let cur = null;                                                    // одно окно за раз

  const fresh = (W) => Object.assign(W, { sid: null, st: null, node: null, went: false, byNode: false, err: "", busyHost: "", seq: (W.seq || 0) + 1, pwShow: false,
    choice: { products: freeProducts({}), take: null, ga_mode: "lite", gv_mode: "pro", domain: "", families: null, group: "", shield: { scan: true, vk: true },
      gv_panel_port: "", gv_sub_port: "", ga_port: "", ga_dns: "", addr4: "", addr6: "", accept_terms: false }, more: false, access: null });

  function open(host, o) {
    if (cur) { try { cur.d.box.focus(); } catch (e) { /* окна уже нет */ } return; }
    H = host; el = host.el; t = host.t; U = host.U; N = host.api;
    const W = fresh({ host: "", port: "22", auth: "password", other: false, at: Date.now() });
    // как «Добавить ключ»: значок в шапке, размер md; подзаголовок — адрес ноды с шага 2 (Н-5: «… · 192.0.2.10»)
    W.d = H.openDialog({ icon: "server", size: "md", title: t("nw.title"), sub: "-", onClose: () => closed(W) });
    W.subEl = W.d.box.querySelector(".gx-sheet__sub");
    W.hide = () => leave(W, true);
    window.addEventListener("pagehide", W.hide);
    cur = W;
    if (o && o.resume) W.busyHost = "?";
    // {again: {host, port}} — «Проверить снова» у ноды с отказом (мастер, Н-99): тот же адрес — сразу новая сессия, как
    // «Проверить снова» этого окна после отказа пробы; прежнюю запись отказа сервер убирает сам (flow._same_host)
    const again = o && !o.resume && isObj(o.again) && typeof o.again.host === "string" && o.again.host ? o.again : null;
    if (again) {
      W.host = again.host.trim();
      const port = Number(again.port);
      if (Number.isInteger(port) && port > 0 && port < 65536 && port !== 22) { W.port = String(port); W.other = true; }
    }
    // NODE-HDR: {node: id, host} — метка хода в шапке панели: окно сразу на шаге «Установка» этой ноды (кольцо, выходы,
    // поломка с «Проверить снова», «Готово» и «Показать доступ») — по записи ноды (pollNode), без сессии добавления
    const nodeId = o && !o.resume && !again && typeof o.node === "string" && /^n-[0-9a-f]{8}$/.test(o.node) ? o.node : "";
    if (nodeId) Object.assign(W, { went: true, byNode: true, host: typeof o.host === "string" ? o.host : "", st: { step: "started", node: nodeId } });
    draw(W);
    if (again) start(W);
    else if (nodeId) pollNode(W);
  }
  // окно закрыто: до «Поставить» — отмена (на сервере _abort, записи нет); после — установка идёт службой
  function closed(W) {
    window.removeEventListener("pagehide", W.hide);
    W.seq += 1;
    leave(W, false);
    if (cur === W) cur = null;
    H.onClosed();
  }
  function leave(W, keep) {
    if (W.sid && !W.went && W.st && FINAL.indexOf(W.st.step) < 0) N.cancel({ sid: W.sid }, keep).catch(() => {});
  }
  const stepOf = (W) => {
    const st = W.st;
    if (W.went || (st && (st.phase === "check" || st.phase === "setup" || st.step === "started"))) return 3;
    if (st && (st.step === "what" || st.phase === "what")) return 2;
    return 1;
  };
  // Н-117 (круг 15): «Взять выходы с установленного» ничего не ставит — шаг 3, заголовок и подпись окна говорят
  // «подключаем», а не «ставим» / «установка продолжится» (строка ноды тоже — «подключается»). Окно из шапки (byNode)
  // выбора не знает — по записи ноды (step «take»)
  const takingOf = (W) => !!(W.node && W.node.step === "take") || (!W.byNode && W.choice && W.choice.take === true);
  function strip(n, take) {
    return el("div", { class: "gx-steps", role: "list" }, ["nw.s1", "nw.s2", take ? "nw.s3take" : "nw.s3"].map((k, i) =>
      el("span", { class: "gx-step" + (i + 1 < n ? " is-done" : i + 1 === n ? " is-on" : ""), role: "listitem", "aria-current": i + 1 === n ? "step" : null },
        el("span", { class: "gx-step__n" }, i + 1 < n ? H.icon("check", 12) : String(i + 1)), document.createTextNode(t(k)))));
  }
  const lab = (text) => el("div", { class: "gx-field__l", text });
  const busyLine = (text) => el("div", { class: "gx-busy", role: "status" }, el("span", { class: "gx-spin" }),
    el("div", { class: "gx-busy__b" }, el("div", { class: "gx-busy__t", text })));
  const lastLine = (st) => arr(st && st.lines).slice(-1)[0] || t("nw.working");
  // stand 3.3.7.23 §5a: «the address is already a node» / «the product is already there» are not failures — their words
  // say what is on the node and what to do; the raw code under them (E_PRODUCT_PRESENT) told the person nothing
  const codeOf = (st) => (st && st.code && ["E_USAGE", "E_NODE_PRESENT", "E_PRODUCT_PRESENT"].indexOf(String(st.code)) < 0 ? String(st.code) : "");
  // stand 3.3.7.23 §5e: a refusal by Kaskad's own record of the address (st.record — the server) — «Удалить ноду» opens
  // the panel's dialog of that node (its choice and confirmation); the wizard has no such dialog (no H.delNode)
  const refusal = (st, text) => U.al("danger", st.text || st.message || t("nw.failed"), text || "", { code: codeOf(st), role: "alert",
    btns: typeof st.record === "string" && H && typeof H.delNode === "function" ? [dropBtn(st.record)] : [] });
  // review D-a: while that node is being deleted (after its choice; tens of seconds) the button is off — one deletion
  const dropBtn = (id) => { const b = U.btn(t("nd.del"), "dsoft", () => dropRecord(id)); if (cur && cur.dropping === id) b.disabled = true; return b; };
  const hostOf = (W) => (W.st && W.st.host) || W.host;
  // the panel's stream mode (stream.js); the wizard has none — false
  const streamOn = () => !!(typeof window !== "undefined" && window.KaskadStream && window.KaskadStream.on);
  // «ssh-ed25519» → «ED25519»; отпечаток — группами по 7 знаков (Н-2), коротко — начало и конец (Н-3)
  const keyType = (k) => String(k || "").replace(/^ssh-/, "").replace(/^ecdsa-sha2-.*$/, "ecdsa").toUpperCase();
  const fpBody = (fp) => String(fp || "").replace(/^SHA256:/, "");
  const fpGroups = (fp) => "SHA256: " + (fpBody(fp).match(/.{1,7}/g) || []).join(" ");
  const fpShort = (fp) => { const b = fpBody(fp); return "SHA256:" + (b.length > 9 ? b.slice(0, 4) + "…" + b.slice(-3) : b); };

  // NODE-STILL (3.3.7.22): the poll of the session answers every ≤ 4 s even when nothing changed (wait_change, demo
  // mock: 0.7 s) and the node list every 2 s. A frame that shows the same as the one on screen keeps the nodes on
  // screen: what a person types (the root password is in no state — a new field was empty), focus, caret, scroll of
  // the body, no jump of the window. Same, node by node (sameNode): tag, attributes and text as the new node — as the
  // node on screen shows them, or as the last frame built them there (W.last: what changed on screen came from
  // elsewhere — «Режим стрима» masks addresses, an extension tags a field, a copy button ticks); a field — the value
  // it was built with is still wanted, or the state took what is typed (trimmed too); a node marked _live (the clock
  // and the joke of step 3) differs by its text only — that is put in place. Anything else — the frame is new, as
  // before (its handlers see the new state).
  const FORM = { INPUT: 1, TEXTAREA: 1, SELECT: 1 };
  const valOf = (n) => (n.type === "checkbox" || n.type === "radio" ? n.checked : n.value);
  let PEND = [];                                                     // what a kept frame puts in place: [node, "kv" | "text", value]
  function snap(n) {                                                 // what a frame built: tags, attributes, texts (a copy of the
    if (n.nodeType !== 1) return { t: n.nodeType, n: n.nodeName, d: n.nodeValue };   // nodes would load an img or a video)
    const a = new Map();
    for (const x of n.attributes) a.set(x.name, x.value);
    return { t: 1, n: n.nodeName, a, k: Array.from(n.childNodes, snap) };
  }
  function looks(a, b) {                                             // the node on screen itself (not its children) shows the same
    if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) return false;
    if (a.nodeType !== 1) return a.nodeValue === b.nodeValue;
    const bt = b.attributes;
    if (a.attributes.length !== bt.length) return false;
    for (const x of bt) if (a.getAttributeNS(x.namespaceURI, x.localName) !== x.value) return false;
    return true;
  }
  function built(s, b) {                                             // the same — as the last frame built it there (s: its snap)
    if (!s || s.t !== b.nodeType || s.n !== b.nodeName) return false;
    if (s.t !== 1) return s.d === b.nodeValue;
    const bt = b.attributes;
    if (s.a.size !== bt.length) return false;
    for (const x of bt) if (s.a.get(x.name) !== x.value) return false;
    return true;
  }
  function builtDeep(s, b) {
    if (!built(s, b)) return false;
    if (s.t !== 1) return true;
    const bk = b.childNodes;
    if (s.k.length !== bk.length) return false;
    for (let i = 0; i < bk.length; i++) if (!builtDeep(s.k[i], bk[i])) return false;
    return true;
  }
  function inert(b) {                                                // no field and no _live node inside
    if (b.nodeType !== 1) return true;
    if (FORM[b.nodeName] || b._live || b.querySelector("input, textarea, select")) return false;
    for (const x of b.getElementsByTagName("*")) if (x._live) return false;
    return true;
  }
  // a — on screen, s — the snap of what the last frame built there (null: unknown), b — the new one
  function sameNode(a, s, b) {
    const mark = PEND.length;
    if (looks(a, b) || (a.nodeType === b.nodeType && a.nodeName === b.nodeName && built(s, b))) {
      let ok = true;
      if (FORM[a.nodeName]) {
        const want = valOf(b), now = valOf(a);
        ok = a._kv === want || want === now || (typeof now === "string" && want === now.trim());
        if (ok) PEND.push([a, "kv", want]);
      }
      if (ok && b._live) { PEND.push([a, "text", b.textContent]); return true; }
      if (ok && (a.nodeType !== 1 || sameKids(a.childNodes, s && s.t === 1 ? s.k : null, b.childNodes))) return true;
      PEND.length = mark;
    }
    // the node on screen was changed by something else (a copy tick, an extension) and the frame builds what it built
    return !!s && builtDeep(s, b) && inert(b);
  }
  function sameKids(ak, sk, bk) {
    if (sk && sk.length !== bk.length) sk = null;
    if (ak.length !== bk.length) {                                   // children put there by something else: as built — kept
      if (!sk) return false;
      for (let i = 0; i < bk.length; i++) if (!(builtDeep(sk[i], bk[i]) && inert(bk[i]))) return false;
      return true;
    }
    for (let i = 0; i < bk.length; i++) if (!sameNode(ak[i], sk ? sk[i] : null, bk[i])) return false;
    return true;
  }
  function draw(W) {
    if (!W.d.box.isConnected) return;
    if (!W.st || W.st.step !== "password") W.pwShow = false;        // «Показать» lives on the password step only
    const n = stepOf(W);
    const host = n > 1 ? hostOf(W) : "";
    if (W.subEl && W.subTo !== host) { W.subTo = host; W.subEl.textContent = host; }   // what was written, not the masked text
    if (W.subEl && W.subEl.hidden !== !host) W.subEl.hidden = !host;
    const body = [strip(n, takingOf(W))];
    let foot = [];
    if (n === 1) foot = step1(W, body);
    else if (n === 2) foot = step2(W, body);
    else foot = step3(W, body);
    const kids = body.filter(Boolean), feet = (foot || []).filter(Boolean), last = W.last || { body: null, foot: null };
    W.last = { body: kids.map(snap), foot: feet.map(snap) };         // this frame as built — before the screen (stream) changes it
    PEND = [];
    const ak = W.d.body.childNodes, af = W.d.foot.childNodes;       // body and foot hold what draw put there: the same count
    if (ak.length === kids.length && af.length === feet.length && sameKids(ak, last.body, kids) && sameKids(af, last.foot, feet)) {
      for (const [x, what, v] of PEND) {
        if (what === "kv") x._kv = v;
        else if (v !== (x._liveTo !== undefined ? x._liveTo : x.textContent)) { x._liveTo = v; x.textContent = v; }
      }
    } else {
      W.d.body.replaceChildren(...kids);
      W.d.setFoot(feet);
      for (const box of [W.d.body, W.d.foot]) for (const x of box.querySelectorAll("input, textarea, select")) x._kv = valOf(x);   // the values built
    }
    PEND = [];
    // Н-138 (круг 16): окно показывает отказ ноды (неверный пароль) — метка «нужна помощь» в шапке о том же не горит
    if (refusedHost() && H.onRefused) H.onRefused();
  }
  // адрес ноды, отказ которой сейчас на экране окна этой вкладки, иначе "". REV-R16 B: отказ «нода уже есть» /
  // «продукт уже стоит» (flow._same_host) говорит о другой ноде того же адреса, а не о ней — её «нужна помощь» остаётся
  const NOT_HERS = ["E_NODE_PRESENT", "E_PRODUCT_PRESENT"];
  const refusedHost = () => (cur && cur.d.box.isConnected && cur.st && cur.st.step === "refused" ? (NOT_HERS.indexOf(String(cur.st.code || "")) < 0 ? String(hostOf(cur) || "") : "") : "");

  // ── шаг 1 «Подключение» (Н-1…Н-4) ──
  function step1(W, body) {
    const st = W.st;
    const cancel = U.btn(t("c.cancel"), "tertiary", () => W.d.close(), { md: true });
    if (!st || FINAL.indexOf(st.step) >= 0) {
      let go = null;
      const addr = U.input({ ph: t("nw.addrPh"), value: W.host, mono: true, aria: t("nw.addr"), onInput: (v) => { W.host = v.trim(); if (go) go.disabled = !W.host || !!W.dropping; },
        onEnter: () => { if (go && !go.disabled) go.click(); } });
      body.push(U.field(t("nw.addr"), addr));
      const other = U.btn(t(W.other ? "nw.otherHide" : "nw.other"), "link", () => { W.other = !W.other; draw(W); });
      other.setAttribute("aria-expanded", String(W.other));
      body.push(el("div", {}, other));
      if (W.other) {                                                // Н-4; «Вставлю команду сам» — с частью M
        body.push(U.field(t("nw.port"), U.input({ value: W.port, num: true, im: "numeric", max: 5, aria: t("nw.port"), onInput: (v) => { W.port = v.trim(); } })));
        body.push(lab(t("nw.auth")), U.radio([{ title: t("nw.authPw"), on: W.auth === "password", pick: () => { W.auth = "password"; draw(W); } },
          { title: t("nw.authKey"), on: W.auth === "key", pick: () => { W.auth = "key"; draw(W); } }], { aria: t("nw.auth") }));
      }
      if (st && st.step !== "cancelled") body.push(refusal(st));
      if (st && W.dropping && st.record === W.dropping) body.push(busyLine(t("nw.dropping")));   // review D-a
      if (W.busyHost) body.push(U.al("warning", t("nw.busy", { host: W.busyHost }), "", { btns: [U.btn(t("nw.cancelOther"), "tertiary", () => cancelOther(W))] }));
      if (W.err) body.push(U.al("danger", W.err, ""));
      // U.btn с dis не вешает обработчик — кнопку включаем и выключаем свойством disabled
      go = U.btn(t("nw.next"), "primary", () => start(W), { md: true });
      go.disabled = !W.host || !!W.dropping;
      return [go];
    }
    const port = Number(st.port) && Number(st.port) !== 22 ? ":" + st.port : "";
    const addrRow = { k: t("nw.addr"), v: hostOf(W) + port, mono: true, btns: [U.btn(t("nw.change"), "link", () => change(W))] };
    // review D-b: the short form of the key is masked in stream mode as the full one at «Сверьте» (sec)
    const keyRow = st.fp && st.step !== "fp" ? { k: t("nw.keyOf"), v: fpShort(st.fp), mono: true, s: t("nw.keyOk"), sec: "stm.w.fp" } : null;
    if (st.step === "fp") {                                         // Н-2: отпечаток, пароля ещё нет
      body.push(U.kv([addrRow]), lab(t("nw.fpCheck")),
        U.kv([{ k: t("nw.fpOf", { type: keyType(st.key_type) }), v: fpGroups(st.fp), mono: true, wrap: true, sec: "stm.w.fp", copy: st.fp }]),
        U.p(t((st.auth || W.auth) === "key" ? "nw.fpLaterKey" : "nw.fpLater")));   // Н-72: по способу входа
      if (W.err) body.push(U.al("danger", W.err, ""));
      return [U.btn(t("c.cancel"), "tertiary", () => answer(W, "fp", 2), { md: true }), U.btn(t("nw.fpYes"), "primary", () => answer(W, "fp", 1), { md: true })];
    }
    if (st.step === "password") {                                   // Н-3: ключ сверен, поле пароля
      body.push(U.kv([addrRow, keyRow]));
      let send = null;
      // stand 3.3.7.23 §5c: stream mode — the root password is never shown on screen: no «Показать», always dots
      // (the window masks the address the same way; turning the mode on closes the window — streamChanged)
      const sm = streamOn();
      if (sm) W.pwShow = false;
      // shown or not — in W (NODE-STILL): the next frame of the poll is the same and keeps the field with what is typed
      const pw = U.input({ type: W.pwShow ? "text" : "password", ac: "off", aria: t("nw.password"), onEnter: () => { if (send) send.click(); } });
      const eye = sm ? null : U.btn(t(W.pwShow ? "nw.hide" : "nw.show"), "ghost", () => {
        W.pwShow = pw.type === "password";
        pw.type = W.pwShow ? "text" : "password";
        eye.replaceChildren(document.createTextNode(t(W.pwShow ? "nw.hide" : "nw.show")));
      }, { md: true });
      body.push(U.field(t("nw.password"), pw, { btns: [eye] }));
      if (W.err) body.push(U.al("danger", W.err, ""));
      send = U.btn(t("nw.next"), "primary", () => { const v = pw.value; pw.value = ""; pw.type = "password"; W.pwShow = false; return password(W, v); }, { md: true });
      setTimeout(() => { if (pw.isConnected && !H.isPhone()) pw.focus(); }, 30);
      return [cancel, send];
    }
    if (st.step === "key") {                                        // вход ключом: строка для authorized_keys
      body.push(U.kv([addrRow, keyRow]), U.p(t("nw.keyText")));
      if (st.line) body.push(U.code(st.line, { sec: "stm.w.key" }));
      return [cancel, U.btn(t("nw.keyDone"), "primary", () => answer(W, "key", 1), { md: true })];
    }
    if (st.step === "retake") {                                     // NODE-RETAKE: нода другого Kaskad — забрать с согласия
      const left = st.was === "left";                              // осталась от прежнего Kaskad (без его node.json)
      body.push(U.kv([addrRow, keyRow]), U.al("warning", t(left ? "nw.retakeLeftQ" : "nw.retakeQ"), t(left ? "nw.retakeLeftText" : "nw.retakeText"), { role: "alert" }));
      if (W.err) body.push(U.al("danger", W.err, ""));
      return [U.btn(t("c.cancel"), "tertiary", () => answer(W, "retake", 2), { md: true }), U.btn(t("nw.retakeYes"), "primary", () => answer(W, "retake", 1), { md: true })];
    }
    body.push(U.kv([addrRow, keyRow]));
    body.push(busyLine(st.step === "starting" || st.step === "scan" ? t("nw.scan") : lastLine(st)));
    return [cancel];
  }

  // ── шаг 2 «Что ставим» (Н-5…Н-7) ──
  function nExits(c, f) {
    const fams = c.families || (arr(f.v6).length ? [4, 6] : [4]);
    const eff = fams.filter((x) => x === 4 || (c.addr6 !== "none" && arr(f.v6).length));
    return c.products.length * eff.length;
  }
  // выходы по IPv6 будут: семейство выбрано (или по умолчанию — у ноды есть IPv6) и адрес IPv6 не «без него»
  const v6Planned = (c, f) => famsOf(c, f).indexOf(6) >= 0 && c.addr6 !== "none" && arr(f.v6).length > 0;
  function factsLine(f) {
    const mem = f.mem_mb ? (Math.round(f.mem_mb / 102.4) / 10) + " " + t("nw.gb") : "";
    return [f.os, mem, arr(f.v6).length ? t("nw.v6yes") : t("nw.v6no"), f.ufw && f.ufw.active ? t("nw.ufw") : ""].filter(Boolean).join(" · ");
  }
  const groupsOf = () => arr(H.groups());
  const famsOf = (c, f) => c.families || (arr(f.v6).length ? [4, 6] : [4]);
  function summary(c, f) {
    const fams = famsOf(c, f);
    const g = c.group ? (groupsOf().find((x) => x.v === c.group) || { l: c.group }).l : "";
    return [fams.length === 2 ? t("nw.fam46") : "IPv" + fams[0], g ? t("nw.sumGroup", { g }) : t("nw.sumGroupDef"),
      c.shield.scan || c.shield.vk ? t("nw.sumShield") : t("nw.sumNoShield")].join(" · ");
  }
  const pickName = (p) => p.name || t(p.t);              // имена продуктов не переводятся
  const pickOf = (c) => PICKS.find((p) => p.p.length === c.products.length && p.p.every((x) => c.products.indexOf(x) >= 0)) || PICKS[0];
  function step2(W, body) {
    const st = W.st, f = (st && st.facts) || {}, c = W.choice, have = f.products || {};
    const refused = !!(st && FINAL.indexOf(st.step) >= 0);
    // U2, Н-65: продукт уже стоит (поставлен руками или нода убрана из Kaskad) — «Взять выходы»: Kaskad ничего не ставит,
    // только заводит в продукте своих пользователей; выбран сам, пока человек не выбрал иное (Н-117, круг 15: и когда
    // стоит не тот продукт, что выбран по умолчанию, — ноду добавляют снова, чтобы взять её выходы)
    const present = Object.keys(TITLE).filter((id) => have[id]);
    // Н-75: взять нельзя (проба спросила goInstaller) — вариант недоступен с причиной сразу, а не отказ после нажатия;
    // выбран тогда первый вариант, где ничего не стоит (нет такого — ничего, кнопка выключена)
    const takeNo = isObj(f.take_no) && f.take_no.text ? String(f.take_no.text) : "";
    if (c.take === null && present.length) {
      if (takeNo) { c.take = false; c.products = freeProducts(have); } else { c.take = true; c.products = present.slice(); }
    }
    if (c.take && (!present.length || takeNo)) { c.take = false; c.products = freeProducts(have); }
    // Н-7: отказ проверки — на месте строки фактов
    body.push(refused ? refusal(st, t("nw.noChange")) : U.p(t("nw.checked", { facts: factsLine(f) })));
    const ga = c.products.indexOf("goamnezia") >= 0, gv = c.products.indexOf("govless") >= 0;
    if (ga && gv) c.ga_mode = "lite";                 // оба — goAmnezia Pro только «Лайт» (правило сервера, web.what_opts)
    const needDomain = !c.take && ((ga && c.ga_mode !== "lite") || (gv && c.gv_mode === "pro"));
    let go = null;
    const ok = () => c.products.length && (c.take || c.accept_terms) && (!needDomain || c.domain);
    const sync = () => { if (go) go.disabled = !ok(); };
    // Н-103 (круг 14): goAmnezia Pro отдаёт по выходу на каждый включённый профиль (3.1 и 2.0 — четыре на два адреса), а
    // сколько профилей включено, нода скажет, только выдав выходы, — число не обещаем: «по выходу на профиль и адрес»
    const takeN = (prods) => (prods.indexOf("goamnezia") >= 0 ? t("nw.nOutProf") : H.tn("nw.nOut", nExits(Object.assign({}, c, { products: prods }), f)));
    if (!W.more || refused || c.take) {
      const take = present.length ? { title: t("nw.take"), desc: refused || takeNo ? "" : takeN(present),
        note: takeNo || t("nw.takeNote", { v: present.map((id) => TITLE[id] + " " + have[id]).join(", ") }), on: !!c.take, dis: refused || !!takeNo,
        pick: () => { c.take = true; c.products = present.slice(); W.more = false; draw(W); } } : null;
      body.push(lab(t("nw.what")), U.radio(PICKS.map((p) => {
        const busy = p.p.filter((id) => have[id]);
        return { title: pickName(p), desc: refused ? "" : H.tn("nw.nOut", nExits(Object.assign({}, c, { products: p.p }), f)),
          note: busy.length ? t("nw.present", { v: busy.map((id) => TITLE[id] + " " + have[id]).join(", ") }) : "",
          on: !c.take && pickOf(c) === p, dis: refused || busy.length > 0,
          pick: () => { c.take = false; c.products = p.p.slice(); if (p.id === "both") c.ga_mode = "lite"; draw(W); } };
      }).concat(take ? [take] : []), { aria: t("nw.what") }));
      if (!refused && c.take) body.push(U.p(t("nw.takeText")));
      else if (!refused) {
        const tune = U.btn(t("nw.tune"), "link", () => { W.more = true; draw(W); });
        tune.setAttribute("aria-expanded", "false");
        body.push(el("div", { class: "gx-toolbar" }, el("span", { class: "gx-p", text: summary(c, f) }), el("span", { class: "gx-toolbar__sp" }), tune));
        if (needDomain) body.push(domainField(c, sync));
        // goVLESS по умолчанию работает через TLS своим доменом (владелец 20.10) и теперь выбран сразу — домена у ноды
        // нет: Reality одним нажатием здесь же, а не выключенная «Поставить» с выбором под «Настроить»; обратно — тоже
        if (gv && c.gv_mode === "pro" && !(ga && c.ga_mode !== "lite")) body.push(el("div", {}, U.btn(t("nw.noDomain"), "link", () => { c.gv_mode = "lite"; draw(W); })));
        else if (gv && c.gv_mode === "lite") body.push(el("div", { class: "gx-toolbar" }, el("span", { class: "gx-p", text: t("nw.gvLiteNow") }), el("span", { class: "gx-toolbar__sp" }),
          U.btn(t("nw.haveDomain"), "link", () => { c.gv_mode = "pro"; draw(W); })));
      }
    } else {                                                         // Н-6: «Настроить» раскрыто
      const hide = U.btn(t("nw.tuneHide"), "link", () => { W.more = false; draw(W); });
      hide.setAttribute("aria-expanded", "true");
      body.push(U.kv([{ k: t("nw.what"), v: pickName(pickOf(c)) + " · " + H.tn("nw.nOut", nExits(c, f)), btns: [U.btn(t("nw.change"), "link", () => { W.more = false; draw(W); })] }]),
        el("div", {}, hide));
      tune(W, body, f, ga, gv, sync, needDomain);
    }
    // владелец 14.11: у сервера Kaskad нет IPv6 (facts.kaskad_v6 — сервер спросил своё ядро о маршруте и адресе) — выходы
    // ноды по IPv6 не заработают, устройства молча пойдут по IPv4: сказать до «Поставить» / «Взять», с «Только IPv4»
    if (!refused && f.kaskad_v6 === false && v6Planned(c, f)) body.push(U.al("warning", t("nw.k6T"), t("nw.k6B"), {
      btns: arr(f.v4).length ? [U.btn(t("nw.k6Only4"), "tertiary", () => { c.families = [4]; draw(W); })] : [] }));
    if (!refused && !c.take) {
      // предупреждения ufw — те же, что говорит flow.add в CLI (gw_nodes.ui.ufw_*), но до «Поставить», а не после
      if (f.ufw && f.ufw.limit22) body.push(U.al("warning", t("nw.ufwLimit22"), ""));
      if (f.ufw && f.ufw.active && needDomain) body.push(U.al("warning", t("nw.ufwDomain"), ""));
      body.push(U.check([{ title: t("nw.terms", { names: c.products.map((id) => TITLE[id]).join(t("nw.and")) }), on: c.accept_terms,
        pick: (on) => { c.accept_terms = on; draw(W); } }]));
    }
    if (W.err) body.push(U.al("danger", W.err, ""));
    const back = U.btn(t("nw.back"), "tertiary", () => change(W), { md: true });
    if (refused) return [back, U.btn(t("nw.again"), "primary", () => again(W), { md: true })];
    const goText = c.take && c.products.indexOf("goamnezia") >= 0 ? t("nw.takeGoAll") : H.tn(c.take ? "nw.takeGo" : "nw.go", nExits(c, f));
    go = U.btn(goText, "primary", () => what(W), { md: true });      // не dis: у U.btn с dis нет обработчика
    sync();
    return [back, go];
  }
  function domainField(c, sync) {
    return U.field(t("nw.domain"), U.input({ value: c.domain, mono: true, ph: "vpn.example.com", aria: t("nw.domain"), onInput: (v) => { c.domain = v.trim(); sync(); } }), { hint: t("nw.domainHint") });
  }
  function tune(W, body, f, ga, gv, sync, needDomain) {
    const c = W.choice, re = () => draw(W);
    if (ga && !gv) body.push(U.field(t("nw.gaMode"), U.select(["lite", "lite_site", "pro"].map((m) => ({ v: m, l: t(GA_MODE[m]) })), c.ga_mode, (v) => { c.ga_mode = v; re(); })));
    if (gv) body.push(U.field(t("nw.gvMode"), U.select(["pro", "lite"].map((m) => ({ v: m, l: t(GV_MODE[m]) })), c.gv_mode, (v) => { c.gv_mode = v; re(); })));
    if (needDomain) body.push(domainField(c, sync));
    const v6 = arr(f.v6).length > 0, fams = famsOf(c, f);
    body.push(U.seg([[[4], "IPv4"], [[6], "IPv6"], [[4, 6], t("nw.fam46")]].map((x) => ({ label: x[1], dis: x[0].indexOf(6) >= 0 && !v6,
      on: JSON.stringify(fams) === JSON.stringify(x[0]), pick: () => { c.families = x[0]; re(); } })), { label: t("nw.families") }));
    body.push(U.field(t("nw.group"), U.select([{ v: "", l: t("nw.groupDefault") }].concat(groupsOf()), c.group, (v) => { c.group = v; })));
    body.push(lab(t("nw.shield")), U.check([{ title: t("nw.shScan"), on: c.shield.scan, pick: (on) => { c.shield.scan = on; re(); } },
      { title: t("nw.vk"), on: c.shield.vk, pick: (on) => { c.shield.vk = on; re(); } }]));
    if (gv) {
      body.push(U.field(t("nw.gvPanel"), U.input({ value: c.gv_panel_port, num: true, im: "numeric", ph: t("nw.auto"), onInput: (v) => { c.gv_panel_port = v.trim(); } })));
      body.push(U.field(t("nw.gvSub"), U.input({ value: c.gv_sub_port, num: true, im: "numeric", ph: t("nw.auto"), onInput: (v) => { c.gv_sub_port = v.trim(); } })));
    }
    if (ga) {
      body.push(U.field(t("nw.gaPort"), U.input({ value: c.ga_port, num: true, im: "numeric", ph: "443", onInput: (v) => { c.ga_port = v.trim(); } })));
      body.push(U.field(t("nw.gaDns"), U.input({ value: c.ga_dns, mono: true, ph: "1.1.1.1, 1.0.0.1", onInput: (v) => { c.ga_dns = v.trim(); } })));
    }
    if (arr(f.v4).length > 1) body.push(U.field(t("nw.addr4"), U.select([{ v: "", l: t("nw.auto") }].concat(arr(f.v4).map((a) => ({ v: a, l: a }))), c.addr4, (v) => { c.addr4 = v; })));
    if (v6) body.push(U.field(t("nw.addr6"), U.select([{ v: "", l: t("nw.auto") }, { v: "none", l: t("nw.addr6none") }].concat(arr(f.v6).map((a) => ({ v: a, l: a }))), c.addr6, (v) => { c.addr6 = v; re(); })));
  }

  // ── шаг 3 «Установка» (Н-8, Н-9): кольцо из 5 этапов ──
  function ringOf(W) {
    const n = W.node, st = W.st;
    if (n && n.ring) return n.ring;
    if (st && st.ring) return { stage: st.ring.stage, part: Number(st.ring.stage_part) || 0, error: !!st.ring.error, fact: st.ring.fact || "", since: st.ring.since };
    return { stage: 1, part: 0, error: !!(st && FINAL.indexOf(st.step) >= 0 && st.step !== "started"), fact: lastLine(st), since: null };
  }
  const SVG = "http://www.w3.org/2000/svg";
  const sv = (tag, a) => { const n = document.createElementNS(SVG, tag); Object.keys(a).forEach((k) => n.setAttribute(k, a[k])); return n; };
  // дуга этапа i (0–4) от верха по часовой, доля part; между этапами — зазор 6°
  function arc(i, part) {
    const R = 56, C = 64, gap = 6, a0 = -90 + i * 72 + gap / 2, a1 = a0 + (72 - gap) * Math.max(0.02, Math.min(1, part));
    const pt = (a) => [(C + R * Math.cos(a * Math.PI / 180)).toFixed(2), (C + R * Math.sin(a * Math.PI / 180)).toFixed(2)];
    const p0 = pt(a0), p1 = pt(a1);
    return "M " + p0[0] + " " + p0[1] + " A " + R + " " + R + " 0 0 1 " + p1[0] + " " + p1[1];
  }
  function ringEl(r, done) {
    const svg = sv("svg", { viewBox: "0 0 128 128", "aria-hidden": "true", focusable: "false" });
    for (let i = 1; i <= 5; i++) {
      const s = done || i < r.stage ? " is-done" : i === r.stage && r.error ? " is-bad" : "";
      svg.append(sv("path", { d: arc(i - 1, 1), class: "gx-nring__s" + s }));
      if (!done && !r.error && i === r.stage && r.part > 0) svg.append(sv("path", { d: arc(i - 1, r.part), class: "gx-nring__p" }));
    }
    const n = done ? 5 : r.stage;
    return el("div", { class: "gx-nring", role: "img", "aria-label": t(STAGE[n] || STAGE[1]) + ", " + t("nw.nOf5", { n }) }, svg,
      el("div", { class: "gx-nring__c" }, el("span", { class: "gx-nring__t", text: t(STAGE[n] || STAGE[1]) }), el("span", { class: "gx-nring__n", text: t("nw.nOf5", { n }) })));
  }
  // выходы ноды: состояние — из ресурса exits панели (точка состояния — только у строки выхода). Н-101 (круг 14): правило
  // панели (её pstate) — «не отвечает» только у выхода, который проверки признали нерабочим (health «off»); новый выход
  // до своих первых настоящих проверок (health «unknown») — «проверяется», а не красная метка через 5 с после запуска.
  // Имя — то же, что в списках выходов (строка пула: «VLESS · адрес», Н-102); пока строки нет — то же имя из записи ноды
  // (where, Н-112: не внутреннее «k-…-v4»)
  const xState = (r) => (!r ? "wait" : r.usable ? "up" : (r.pstate || r.health) === "unknown" ? "check" : "down");
  function exitsOf(n) {
    const rows = arr(H.exits());
    return arr(n && n.exits).map((e) => {
      const r = rows.find((x) => x.id === e.id) || null, s = xState(r);
      return { id: e.id || "", name: String((r && r.name) || e.where || e.name || ""), up: s === "up", st: s };
    });
  }
  // ещё ждём проверок: есть выход с id, который проверяется или ещё не в списке, и не прошло NODE_SETTLE_MS после
  // «Готово». Выход без id (пул отказал: такой ключ там уже есть) проверки не ждёт — итог «Готово: работают a из n»
  const settled = (W) => !!W.doneAt && Date.now() - W.doneAt > NODE_SETTLE_MS;
  const stillChecking = (W, xs) => !settled(W) && xs.some((x) => x.id && (x.st === "check" || x.st === "wait"));
  function step3(W, body) {
    const st = W.st, n = W.node, r = ringOf(W);
    const done = !!(n && ["access", "ack", "done"].indexOf(n.step) >= 0 && !r.error);
    const bad = r.error || !!(st && ["refused", "failed", "lost"].indexOf(st.step) >= 0);
    const xs = exitsOf(n), up = xs.filter((x) => x.up).length, checking = stillChecking(W, xs);
    // Н-103: «Взять выходы» goAmnezia Pro — по выходу на каждый включённый профиль: сколько, нода скажет, когда их выдаст.
    // NODE-HDR: окно из шапки (byNode) выбора не знает — число выходов только по записи ноды
    // Н-128 (круг 16): «Ставим 4 выхода» — по плану, пока выходы приходят по одному (не «Ставим 1 выход» на этапе 4);
    // пришло больше плана — по факту
    // окно из шапки (byNode) выбора не знает — план по записи ноды (plan: выходы, которые установка ставит)
    const plan = W.byNode ? (W.node && W.node.plan) || 0 : W.choice.take && W.choice.products.indexOf("goamnezia") >= 0 ? 0 : nExits(W.choice, (st && st.facts) || {});
    const want = Math.max(xs.length, plan);
    const take = takingOf(W);
    // Н-101: итог «Готово: работают 3 из 4» — только когда проверены все; пока кто-то «проверяется» — «Проверяю выходы»
    const head = !done ? (want ? H.tn(take ? "nw.taking" : "nw.going", want) : t(take ? "nw.goingTake" : "nw.goingNode")) : up === xs.length ? H.tn("nw.doneAll", xs.length)
      : checking ? t("nw.doneCheck", { a: up, n: xs.length }) : t("nw.doneSome", { a: up, n: xs.length });
    body.push(lab(head));
    body.push(ringEl(r, done));
    if (bad) {
      const retry = n && N.retry ? U.btn(t("nw.retry"), "tertiary", () => N.retry(n.id).then(() => pollNode(W), (e) => { W.err = e.message; draw(W); })) : null;
      body.push(n && n.text ? U.al("danger", n.text, "", { code: n.code || "", role: "alert", btns: [retry] }) : refusal(st || {}));
    } else if (!done) {
      const jk = JOKES[r.stage] || JOKES[1];
      // the joke and the clock change with time, not with the state: put in place (_live, NODE-STILL), the frame stays
      const joke = U.p(t(jk[Math.floor((Date.now() - W.at) / 6000) % jk.length]), { center: true });
      joke._live = true;
      body.push(joke);
      const sec = r.since ? Math.max(0, Math.round(Date.now() / 1000 - r.since)) : null;
      const clock = el("small", { class: "gx-small", text: [r.fact, sec !== null ? t("nw.for", { t: H.fmtDur(sec) }) : ""].filter(Boolean).join(" · ") });
      clock._live = true;
      body.push(clock);
    }
    const CHIP = { up: ["nw.xUp", "success"], down: ["nw.xDown", "danger"], check: ["nw.xCheck", "default"], wait: ["nw.xWait", "default"] };
    if (xs.length) body.push(U.list(xs.map((x) => ({ title: x.name, chips: [U.chip(t(CHIP[x.st][0]), CHIP[x.st][1])] }))));
    // «Готово»: продуктом на ноде управляют на самой ноде (учёток для человека Kaskad не создаёт; владелец 12.11)
    const cmds = done ? arr(n.products).map((p) => CMD[typeof p === "string" ? p : p && p.id]).filter(Boolean) : [];
    if (cmds.length) body.push(U.p(t("nw.manage", { cmds: cmds.join(" / ") })));
    // у сервера Kaskad нет IPv6, а у этой ноды есть выходы по IPv6: «не отвечает» у них — от этого (список нод говорит)
    if (W.k6no && arr(n && n.exits).some((e) => isObj(e) && e.family === 6)) body.push(U.al("warning", t("nw.k6T"), t("nw.k6After")));
    if (W.err) body.push(U.al("danger", W.err, ""));
    if (!done && !bad) body.push(U.p(t(take ? "nw.canCloseTake" : "nw.canClose")));
    if (done && n.access === "pending" && !W.access && !N.access) body.push(U.p(t("nw.accessPanel")));     // мастер: доступ — в панели
    else if (done && n.access === "pending" && !W.access) {
      body.push(el("div", { class: "gx-toolbar" }, el("span", { class: "gx-p", text: t("nw.accessOnce") }), el("span", { class: "gx-toolbar__sp" }),
        U.btn(t("nd.access"), "tertiary", () => showAccess(W), { md: true })));
    }
    if (W.access) body.push(U.p(t("nd.accessOnce")), ...W.access.map((x) => U.code(String(x), { sec: "stm.w.pass" })));
    const foot = [];
    if (st && FINAL.indexOf(st.step) < 0 && st.phase === "check") foot.push(U.btn(t("c.cancel"), "tertiary", () => cancel(W), { md: true }));
    // nit 2 (REV NODE-HDR): окно из метки шапки на ноду, которой больше нет, — только «Закрыть» («Назад» открывал пустое окно добавления)
    if (W.byNode && !n && bad) { foot.push(U.btn(t("c.close"), "primary", () => W.d.close(), { md: true })); return foot; }
    if (bad && !n) foot.push(U.btn(t("nw.back"), "tertiary", () => change(W), { md: true }));
    foot.push(done || bad ? U.btn(t("nw.finish"), "primary", () => W.d.close(), { md: true }) : U.btn(t("nw.closeWin"), "tertiary", () => W.d.close(), { md: true }));
    return foot;
  }

  // ── сервер ──
  const bad = (W, e) => { W.err = (e && e.message) || t("nw.failed"); draw(W); };
  async function start(W) {
    W.err = "";
    W.pwShow = false;                                // a new session: the root password field starts hidden
    let r;
    try {
      r = await N.add({ host: W.host, port: Number(W.port) || 22, auth: W.auth });
    } catch (e) {
      if (e && e.code === "busy") { W.busyHost = String((e.data && e.data.host) || "?"); draw(W); return; }
      bad(W, e);
      return;
    }
    W.busyHost = "";
    W.sid = r.sid;
    W.st = r.state || { step: "starting", lines: [] };
    draw(W);
    poll(W);
  }
  // «Изменить» у адреса и «Назад» шага 2: идущая сессия отменяется (_abort), окно — снова адрес (он остаётся в поле)
  async function change(W) {
    if (W.sid && W.st && FINAL.indexOf(W.st.step) < 0) { try { await N.cancel({ sid: W.sid }); } catch (e) { /* сессия уже закрыта */ } }
    fresh(W);
    draw(W);
  }
  // «Проверить снова» после отказа пробы (Н-7): новая сессия на тот же адрес — отпечаток и вход заново
  function again(W) { fresh(W); draw(W); return start(W); }
  // §5e: «Удалить ноду» of the refusal — the record went (H.delNode -> true): the refusal is no longer so, the window is
  // back at the address (kept) and «Дальше»; the record stayed (cancelled, refused) — the refusal stays as it is.
  // Review D-a: from the choice to the end (tens of seconds) — «Удаляю ноду…», the button off (no second press); a
  // failure — the refusal back, with the error under it
  async function dropRecord(id) {
    const W = cur;
    if (!W || W.dropTry) return;                    // one at a time: from the press (its choice too) to the end
    W.dropTry = true;
    const live = () => cur === W && W.d.box.isConnected;
    const why = (e) => { W.err = (e && e.message) || t("nw.failed"); };
    let gone = false;
    try {
      gone = (await H.delNode(id, { onGo: () => { W.dropping = id; W.err = ""; if (live()) draw(W); }, onFail: why })) === true;
    } catch (e) { why(e); }
    const was = !!W.dropping;
    W.dropping = null;
    W.dropTry = false;
    if (!live()) return;
    if (gone && W.st && W.st.step === "refused" && W.st.record === id) { fresh(W); draw(W); } else if (was || W.err) draw(W);
  }
  async function cancelOther(W) {
    try { await N.cancel({ other: true }); W.busyHost = ""; draw(W); } catch (e) { bad(W, e); }
  }
  async function poll(W) {
    const mine = W.seq;
    while (W.seq === mine && W.d.box.isConnected && W.sid && W.st && FINAL.indexOf(W.st.step) < 0) {
      try {
        const r = await N.state({ sid: W.sid, since: W.st.updated || 0 });
        if (W.seq !== mine) return;
        W.st = r.state;
        draw(W);
      } catch (e) {
        if (W.seq !== mine) return;
        if (e && e.code === "sid") { W.st = Object.assign({}, W.st, { step: "lost", text: e.message }); draw(W); return; }
        await new Promise((res) => setTimeout(res, 1500));
      }
    }
    if (W.seq === mine && W.st && W.st.step === "started") pollNode(W);
  }
  async function pollNode(W) {
    const mine = W.seq;
    while (W.seq === mine && W.d.box.isConnected) {
      try {
        const d = await N.list();
        if (W.seq !== mine) return;
        const n = arr(d.nodes).find((x) => x.id === W.st.node);
        W.k6no = d.kaskad_v6 === false;
        // NODE-HDR: окно из шапки на ноду, которой больше нет (удалили в другой вкладке) — так и сказать, без вечного опроса
        if (!n && W.byNode) { W.st = { step: "lost", node: W.st.node, text: t("nw.nodeGone") }; W.node = null; draw(W); return; }
        if (n) W.node = { id: n.id, step: String(n.step || ""), access: String(n.access || ""), code: n.code || "", text: String(n.text || ""), exits: arr(n.exits), products: arr(n.products),
          plan: Math.max(0, Math.min(99, Math.floor(Number(n.plan) || 0))),
          ring: isObj(n.ring) ? { stage: Number(n.ring.stage) || 1, part: Number(n.ring.stage_part) || 0, error: n.ring.error === true, fact: String(n.ring.fact || ""), since: Number(n.ring.since) || null } : null };
        draw(W);
        // выходы ноды появились — их состояние из ресурса exits панели (строки «работает / не отвечает»)
        if (n && arr(n.exits).length) Promise.resolve(H.loadExits()).then(() => draw(W), () => {});
        if (n && n.ring && n.ring.error && !n.running) return;
        if (n && ["access", "ack", "done"].indexOf(n.step) >= 0) {
          // Н-101: установка кончилась, а выход ещё проверяется — опрос дальше (не дольше 3 мин), итог окна пересчитается сам
          W.doneAt = W.doneAt || Date.now();
          if (!stillChecking(W, exitsOf(W.node))) { draw(W); return; }          // итог — с последним состоянием
        }
      } catch (e) { /* сеть: следующий круг */ }
      await new Promise((res) => setTimeout(res, 2000));
    }
  }
  async function answer(W, step, value) {
    W.err = "";
    try {
      const r = await N.answer({ sid: W.sid, step, value });
      W.st = r.state;
    } catch (e) { bad(W, e); return; }
    draw(W);
  }
  async function password(W, pw) {
    W.err = "";
    if (!pw) { W.err = t("nw.passwordEmpty"); draw(W); return; }
    try {
      const r = await N.password(W.sid + "\n" + pw);
      W.st = r.state;
    } catch (e) { bad(W, e); return; }
    draw(W);
  }
  function whatValue(c) {
    const port = (v) => (v === "" ? null : Number(v));
    if (c.take) return { take: true, families: c.families, group: c.group || null, addr4: c.addr4 || null, addr6: c.addr6 || null };
    return { products: c.products.slice(), ga_mode: c.products.indexOf("goamnezia") >= 0 ? c.ga_mode : null, gv_mode: c.products.indexOf("govless") >= 0 ? c.gv_mode : null,
      domain: c.domain || null, families: c.families, group: c.group || null, shield: Object.assign({}, c.shield), gv_panel_port: port(c.gv_panel_port),
      gv_sub_port: port(c.gv_sub_port), ga_port: port(c.ga_port), ga_dns: c.ga_dns ? c.ga_dns.split(",").map((x) => x.trim()).filter(Boolean) : null,
      addr4: c.addr4 || null, addr6: c.addr6 || null, accept_terms: c.accept_terms === true };
  }
  async function what(W) {
    W.err = "";
    try {
      const r = await N.answer({ sid: W.sid, step: "what", value: whatValue(W.choice) });
      W.went = true;                                 // «Поставить N выходов» — закрыть окно больше не отмена
      W.st = r.state;
    } catch (e) { bad(W, e); return; }
    draw(W);
  }
  async function cancel(W) {
    try { const r = await N.cancel({ sid: W.sid }); if (r.state) W.st = r.state; } catch (e) { bad(W, e); return; }
    draw(W);
  }
  async function showAccess(W) {
    try {
      const r = await N.access(W.node.id);
      W.access = r.shown ? arr(r.lines) : [];
      if (!r.shown) W.err = t(r.lost ? "nd.accessLost" : "nd.accessGone");
    } catch (e) { bad(W, e); return; }
    draw(W);
  }

  // хозяин — панель: компоненты, окна, API и ресурсы ядра (K)
  const panelHost = (K) => ({ el: K.el, t: K.t, tn: K.tn, U: K.U, icon: K.icon, isPhone: K.isPhone, fmtDur: K.fmtDur, openDialog: K.openDialog,
    api: K.API.nodes, exits: () => (K.R.exits && K.R.exits.loaded && K.R.exits.data ? K.R.exits.data.rows : []), loadExits: () => K.load("exits"),
    groups: () => {
      const pol = K.R.policy && K.R.policy.data && !K.R.policy.missing ? arr(K.R.policy.data.policy && K.R.policy.data.policy.groups) : [];
      return pol.filter((g) => g.role !== "ru").map((g) => ({ v: g.id, l: String(g.name || g.label || g.id) }));
    },
    onClosed: () => K.load("nodes"), onRefused: () => { if (K.ndWinSeen) K.ndWinSeen(); },
    delNode: K.ndDelId ? (id, o) => K.ndDelId(id, o) : null });
  window.KaskadNodeAdd = { open, close: () => { if (cur) cur.d.close(); }, isOpen: () => !!cur, refusedHost };
  const K = window.KaskadPanel;
  if (!K) return;
  // build — как у других частей (K.part требует его): кнопка, открывающая окно; блок «Ноды выхода» зовёт open сам
  K.part("nodes", { build: (box) => box.replaceChildren(K.U.btn(K.t("nd.add"), "tertiary", () => open(panelHost(K), {}), { md: true })),
    open: (o) => open(panelHost(K), o) });
})();
