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
     один из трёх (goAmnezia pro, goVLESS, оба; выбраны оба — владелец 14.11) с числом выходов, сводка настроек и «Настроить», условия галочкой,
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
  const TITLE = { goamnezia: "goAmnezia pro", govless: "goVLESS" };
  const CMD = { goamnezia: "goamnezia", govless: "govless" };                         // меню продукта на ноде (по SSH, root)
  const PICKS = [{ id: "ga", p: ["goamnezia"], name: "goAmnezia pro" }, { id: "gv", p: ["govless"], name: "goVLESS" }, { id: "both", p: ["goamnezia", "govless"], t: "nw.pBoth" }];
  // Что выбрано, пока человек не выбрал сам: оба продукта (владелец 14.11 — мастер обещает «Kaskad сам поставит
  // goAmnezia pro и goVLESS», а окно ставило один goAmnezia pro); один из них на ноде уже стоит — тот, которого нет.
  // have — версии продуктов на ноде по пробе ({} — пробы ещё нет); null — ставить нечего (стоят оба)
  const PICK_FIRST = ["both", "ga", "gv"];
  const freePick = (have) => PICK_FIRST.map((id) => PICKS.find((p) => p.id === id)).find((p) => p.p.every((id) => !(have || {})[id])) || null;
  const freeProducts = (have) => { const p = freePick(have); return p ? p.p.slice() : []; };
  const GA_MODE = { lite: "nw.ga.lite", lite_site: "nw.ga.lite_site", pro: "nw.ga.pro" };
  const GV_MODE = { pro: "nw.gv.pro", lite: "nw.gv.lite" };
  const STAGE = [null, "nw.st1", "nw.st2", "nw.st3", "nw.st4", "nw.st5"];          // кольцо «Ход»: этапы 1–5 (web.stage)
  const NODE_SETTLE_MS = 180000;                     // Н-101: после «Готово» выходы, что ещё проверяются, ждём не дольше
  let cur = null;                                                    // одно окно за раз

  const fresh = (W) => Object.assign(W, { sid: null, st: null, node: null, nodeId: "", went: false, byNode: false, err: "", busyHost: "", sshUser: "", whatBusy: false, ansBusy: false, pwBusy: false, accessBusy: false, changing: false, _focusKey: "", _prevAddr: String(W.host || ""), seq: (W.seq || 0) + 1, _pollSeq: (W._pollSeq || 0) + 1, _lockVer: 0, pwShow: false,
    choice: { products: freeProducts({}), take: null, ga_mode: "lite", gv_mode: "pro", domain: "", families: null, group: "", shield: { scan: true, vk: true }, docker_user_lock: false,
      ufw_enable: false, auto_compat: true, gv_panel_port: "", gv_sub_port: "", ga_port: "", ga_dns: "", addr4: "", addr6: "", accept_terms: false }, more: false, access: null, xui: null, xuiPwShow: false, lockBusy: false, retrying: false, doneAt: 0, retrySettleUntil: 0 });

  function open(host, o) {
    if (cur && cur.d && cur.d.box && !cur.d.box.isConnected) closed(cur);
    if (cur) { try { cur.d.box.focus(); } catch (e) { /* окна уже нет */ } return; }
    H = host; el = host.el; t = host.t; U = host.U; N = host.api;
    const W = fresh({ host: "", port: "22", auth: "password", other: false, at: Date.now() });
    // {again: {host, port}} — retry a refused node on the same address (server clears previous refusal via flow._same_host)
    const again = o && !o.resume && isObj(o.again) && typeof o.again.host === "string" && o.again.host ? o.again : null;
    // NODE-HDR / KT1-M3: {node: id, host} — open by node record (pollNode) with neutral skeleton instead of 1-of-5 flash
    const nodeId = o && !o.resume && !again && typeof o.node === "string" && /^n-[0-9a-f]{8}$/.test(o.node) ? o.node : "";
    const dlgTitle = nodeId && t("nd.node") !== "nd.node" ? t("nd.node") : t("nw.title");
    // как «Добавить ключ»: значок в шапке, размер md; подзаголовок — адрес ноды с шага 2 (Н-5: «… · 192.0.2.10»)
    W.d = H.openDialog({ ape: "nodes", icon: "server", size: "md", title: dlgTitle, sub: "-", onClose: () => closed(W) });
    W.subEl = W.d.box.querySelector(".gx-sheet__sub");
    W.hide = () => leave(W, true);
    window.addEventListener("pagehide", W.hide);
    cur = W;
    // Standalone installers and existing sessions keep the original SSH flow.
    W.methods = !!(H.providers && H.login && !nodeId && !again && !(o && o.resume));
    if (W.methods) {
      W.reveal = () => requestAnimationFrame(() => {
        const job = W.pilot;
        if (job && pilotOn(W) && !W.vpsError && !W.vpsBusy && !streamOn() && !document.hidden &&
            !differentProfile(W, job) && !needsStatus(job) && (!W.d.isTop || W.d.isTop()) && W.d.box.getClientRects().length)
          H.pilotViewed?.(job, true);
      });
      if (W.d.entry) W.d.entry.onReveal = W.reveal;
      document.addEventListener("visibilitychange", W.reveal);
      W.d.body.classList.add("nw-chooser");
      W.newVps = !(o && o.existing);
      if (!W.newVps && o.sshHost) { W.host = o.sshHost; W._prevAddr = String(W.host); }
      W.browser = W.newVps;
      W.pilotId = o && o.pilotId;
      W.provider = o && o.provider;
      W.profile = o && o.profile;
    }
    if (o && o.resume) W.busyHost = "?";
    if (again) {
      W.host = again.host.trim();
      W._prevAddr = W.host;
      const port = Number(again.port);
      if (Number.isInteger(port) && port > 0 && port < 65536 && port !== 22) { W.port = String(port); W.other = true; }
    }
    if (nodeId) Object.assign(W, { went: true, byNode: true, nodeId, host: typeof o.host === "string" ? o.host : "", st: { node: nodeId } });
    draw(W);
    if (again) start(W);
    else if (nodeId) pollNode(W);
    else if (W.browser) loadPartners(W);
  }
  // окно закрыто: до «Поставить» — отмена (на сервере _abort, записи нет); после — установка идёт службой
  function closed(W) {
    if (W.reveal) document.removeEventListener("visibilitychange", W.reveal);
    window.removeEventListener("pagehide", W.hide);
    clearTimeout(W.vpsTimer);
    clearTimeout(W.deadlineTimer);
    W.seq += 1;
    W._pollSeq = (W._pollSeq || 0) + 1;
    W.xui = null;
    W.xuiPwShow = false;
    W.access = null;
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
  const dropBtn = (id) => {
    const b = U.btn(t("nd.del"), "dsoft", () => dropRecord((cur && cur.st && typeof cur.st.record === "string") ? cur.st.record : id));
    b._still = String(id || "");
    if (cur && cur.dropping === id) b.disabled = true;
    return b;
  };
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
    return { t: 1, n: n.nodeName, a, st: n._still, k: Array.from(n.childNodes, snap) };
  }
  function looks(a, b) {                                             // the node on screen itself (not its children) shows the same
    if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) return false;
    if (a.nodeType !== 1) return a.nodeValue === b.nodeValue;
    if (a._still !== b._still) return false;
    const bt = b.attributes;
    if (a.attributes.length !== bt.length) return false;
    for (const x of bt) if (a.getAttributeNS(x.namespaceURI, x.localName) !== x.value) return false;
    return true;
  }
  function built(s, b) {                                             // the same — as the last frame built it there (s: its snap)
    if (!s || s.t !== b.nodeType || s.n !== b.nodeName) return false;
    if (s.t !== 1) return s.d === b.nodeValue;
    if (s.st !== b._still) return false;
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
    if (a.nodeType === 1 && b.nodeType === 1 && (!!a.disabled !== !!b.disabled || !!a.hidden !== !!b.hidden)) return false;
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
  const HOSTERS = { adminvps: "AdminVPS", cloudvps: "Cloud VPS", aeza: "Aeza" };
  const pilotSteps = {
    catalog: "nw.vCatalog", configure: "nw.vConfigure", cart: "nw.vCart", order: "nw.vOrder",
    provision: "nw.vProvision", access: "nw.vAccess", ip_check: "nd.iwRunning", dns: "pv.dns", ssh: "nw.vSsh", install: "nw.vInstall",
    bind: "nw.vBind", check: "nw.vCheck",
  };
  const pilotErrors = {
    profile_paused: "nw.profilePaused",
    dns_pending: "nw.dnsPending", dns_unavailable: "nw.dnsUnavailable", dns_conflict: "nw.dnsConflict",
    protection_failed: "nw.protectionFailed", no_match: "nw.noMatch", ip_failed: "nw.aePaused", no_compatible_plan: "nw.vNoCompatible", node_memory: "nw.vNodeMemory",
    busy: "nw.vBusy", login_required: "nw.vLogin", captcha_required: "nw.vLogin", low_memory: "nw.vMemory",
    payment_required: "nw.vBalance", quote_changed: "nw.vPrice", layout_changed: "nw.vLayout", unavailable: "nw.vUnavailable",
    timeout: "nw.vTimeout", expired: "nw.vExpired", blocked: "nw.vBlocked", not_available: "nw.vMissing",
    invalid: "nw.vInvalid", stale: "nw.vStale", price_changed: "nw.vPrice", cart_not_empty: "nw.vCartFull",
    order_uncertain: "nw.vUncertain", access_required: "nw.vAccessMissing", credentials_required: "nw.vAccessMissing",
    host_key_required: "nw.vFingerprint", host_key_mismatch: "nw.vMismatch", install_failed: "nw.vInstallFailed",
    check_failed: "nw.vCheckFailed", interrupted: "nw.vInterrupted", invalid_target: "nw.vInvalid",
    ssh_failed: "nw.vSshFailed", conflict: "nw.vConflict", link_failed: "nw.vLinkFailed",
  };
  const needsReview = (job) => job?.state === "review" && job.reviewed !== true;
  const pilotActive = (job) => job && ["running", "choose", "awaiting", "trust", "ip_wait", "funding", "login", "ready"].includes(job.state);
  const pilotError = (code) => t(Object.prototype.hasOwnProperty.call(pilotErrors, code) ? pilotErrors[code] : "nw.vUnavailable");
  const pilotButton = (key, action, kind = "tertiary") => U.btn(t(key), kind, action, { md: true });
  const pilotOn = (W) => cur === W && W.browser && W.newVps && W.d.box.isConnected;
  const pilotTime = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
  const termName = (term) => t(term === "hour" ? "nw.vHour" : "nw.vMonth");
  const priceOf = (p) => p.price + " " + p.currency;
  const planTitle = (p) => p.ram_mb ? p.label + " · " + t("nw.vPlanMemory", { mb: p.ram_mb }) : p.label;
  const validMoney = (n) => /^\d{1,12}(\.\d{1,8})?$/.test(String(n));
  const priced = (p) => p && ["month", "hour"].includes(p.term) && validMoney(p.price) &&
    /^(RUB|BYN|EUR|USD)$/.test(p.currency) && typeof p.label === "string" && p.label;
  const paidStop = (job) => job?.state === "recoverable" && !job.reviewed;
  const batchNext = (job) => job?.state === "done" && job.has_next === true;
  const needsStatus = (job) => pilotActive(job) || batchNext(job);
  const productOf = (job) => job.product === "govless" ? "govless" : "goamnezia";
  const productLabel = (job) => job.mode === "pro" ? (productOf(job) === "govless" ? "goVLESS pro TLS" : "goAmnezia pro") : TITLE[productOf(job)] + " Lite";
  // Keep public subdomains aligned with flow.pilot_domain_ok and exit_plan.options.
  const specialZones = new Set(["localhost", "local", "lan", "home", "internal", "arpa", "onion", "alt", "test", "example", "invalid"]);
  const validDomain = (v) => {
    if (typeof v !== "string" || v.length > 253 || !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}(?:[a-z]{2,63}|xn--[a-z0-9-]{0,58}[a-z0-9])$/.test(v)) return false;
    if (specialZones.has(v.slice(v.lastIndexOf(".") + 1))) return false;
    try { return new URL("https://" + v).hostname === v; } catch (_) { return false; }
  };
  const differentProfile = (W, job) => !!job && ((W.provider && W.provider !== job.provider) || (W.profile && W.profile !== job.account_id));
  const dnsHint = (id) => t(id === "cloudvps" ? "nw.dnsManual" : id === "aeza" ? "nw.dnsAeza" : "nw.dnsAdmin");
  const quoteCost = (q) => q.renewal + " " + q.currency;
  function paymentSummary(job, hourly) {
    const q = job.quote;
    const items = [];
    const item = (key, value) => items.push(el("dt", { text: t(key) }), el("dd", { text: value }));
    item(hourly ? "nw.aeFirst" : "nw.vTotal", priceOf(q));
    if (q.renewal) item("nw.renewal", quoteCost(q) + " · " + termName(q.term));
    if (hourly) item("nw.estimate", q.estimate + " " + q.currency);
    if (q.promo === "applied" && q.renewal && /^\d+\.\d{2}$/.test(q.renewal) && /^\d+\.\d{2}$/.test(q.price)) {
      const cents = BigInt(q.renewal.replace(".", "")) - BigInt(q.price.replace(".", ""));
      if (cents > 0n) item("nw.discount", "−" + (cents / 100n) + "." + String(cents % 100n).padStart(2, "0") + " " + q.currency);
    }
    if (job.mode === "pro") item("nw.pilotDomain", job.domain);
    item("nw.vPlan", planTitle(q));
    item("nw.vTerm", hourly ? t("nw.aeTerm") : termName(q.term));
    item("nw.vOs", q.os);
    item("nw.vName", q.name || job.name);
    return el("dl", { class: "nw-invoice" }, items);
  }
  function deadline(W, expires, confirm) {
    const timer = el("span", { class: "nw-deadline" });
    if (!expires) return null;
    const tick = () => {
      const left = Math.max(0, Math.ceil(expires - Date.now() / 1000));
      const duration = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
      timer.textContent = left ? t("nw.limit", { duration, time: pilotTime(expires) }) : t("nw.vExpired");
      timer.classList.toggle("nw-soon", left < 60);
      if (!left && confirm) confirm.disabled = true;
      if (left && pilotOn(W)) W.deadlineTimer = setTimeout(tick, 1000);
    };
    tick();
    return timer;
  }
  function settings(W, body, id) {
    const opts = W.criteria || (W.criteria = { mode: "pro", product: "goamnezia", count: "1", currency: id === "cloudvps" ? "BYN" : "RUB" });
    const pro = opts.mode === "pro";
    const domain = U.input({ value: opts.domain || "", max: 253, ph: "k3-test.example.com", onInput: (v) => {
      opts.domain = v.trim().toLowerCase(); domain.setCustomValidity("");
    } });
    domain.autocomplete = "off";
    domain.spellcheck = false;
    domain.inputMode = "url";
    const country = U.input({ value: opts.country || "", max: 48, ph: t("nw.countryHint"), onInput: (v) => { opts.country = v.trim(); } });
    const count = U.input({ value: opts.count, im: "numeric", max: 16, onInput: (v) => { opts.count = v.trim(); } });
    const budget = U.input({ value: opts.budget || "", im: "decimal", max: 15, ph: t("nw.noLimit"), onInput: (v) => { opts.budget = v.trim().replace(",", "."); } });
    count.required = true;
    count.pattern = "[1-9][0-9]{0,15}";
    budget.pattern = "[0-9]{1,12}([.,][0-9]{1,2})?";
    const currency = U.select(["RUB", "BYN", "EUR", "USD"].map((v) => ({ v, l: v })), opts.currency, (v) => { opts.currency = v; });
    const advanced = el("details", { class: "hp-help", open: !!W.filtersOpen, ontoggle: (e) => {
      if (e.target.isConnected) W.filtersOpen = e.target.open;
    } }, el("summary", { text: t("nw.filters") }), el("div", { class: "hp-form" },
      U.check([{ title: t("nw.pickManual"), on: !!opts.manual, pick: (_, b) => {
        opts.manual = b.getAttribute("aria-checked") !== "true";
        W.filtersOpen = true; draw(W);
      } }]),
      U.field(t("nw.country"), country), el("div", { class: "hp-fields" }, U.field(t("nw.budget"), budget), U.field(t("nw.currency"), currency)),
      pro ? null : U.field(t("nw.count"), count), pro ? null : U.p(t("nw.separate"))));
    body.push(U.seg(["pro", "lite"].map((mode) => ({ label: t(mode === "pro" ? "nw.pro" : "nw.lite"), on: mode === opts.mode,
      pick: () => { opts.mode = mode; draw(W); } })), { aria: t("nw.mode") }));
    body.push(U.field(t("nw.product"), U.select(["goamnezia", "govless"].map((v) => ({ v, l: productLabel({ product: v, mode: opts.mode }) })),
      opts.product, (v) => { opts.product = v; draw(W); })), U.p(t(opts.product === "govless" ? pro ? "nw.protoTls" : "nw.protoVless" : "nw.protoAwg")));
    if (pro) body.push(U.field(t("nw.pilotDomain"), domain), U.p(dnsHint(id)));
    body.push(advanced);
    return (auto = true) => {
      if (auto && pro && !validDomain(opts.domain)) {
        domain.setCustomValidity(t("nw.domainInvalid")); domain.reportValidity(); return null;
      }
      count.setCustomValidity(Number.isSafeInteger(Number(opts.count)) ? "" : t("nw.positive"));
      if ((!pro && !count.checkValidity()) || !budget.checkValidity() || (opts.budget && !(Number(opts.budget) > 0))) {
        advanced.open = true;
        budget.setCustomValidity(opts.budget && !(Number(opts.budget) > 0) ? t("nw.positive") : "");
        if (pro || count.reportValidity()) budget.reportValidity();
        budget.setCustomValidity("");
        return null;
      }
      return { ...(auto && pro ? { mode: "pro", domain: opts.domain } : {}), ...(auto && !opts.manual ? { auto_pick: true } : {}), ...(opts.product === "govless" ? { product: opts.product } : {}),
        ...(opts.country ? { country: opts.country } : {}), ...(!pro && opts.count !== "1" ? { count: Number(opts.count) } : {}),
        ...(opts.budget ? { max_price: opts.budget, currency: opts.currency } : {}) };
    };
  }
  function offerChoice(W, body, foot, job, act) {
    const plans = arr(job.plans).filter((p) => priced(p) && p.id != null);
    const terms = [...new Set(plans.map((p) => p.term))];
    const suggested = plans.find((p) => p.id === job.suggested);
    if (!W.vpsTerm) W.vpsTerm = job.provider === "aeza" && terms.includes("hour") ? "hour" :
      suggested?.term || (terms.includes("month") ? "month" : terms[0]);
    const choices = plans.filter((p) => p.term === W.vpsTerm);
    if (!choices.length) { body.push(U.al("warning", t("nw.vMissing"), "")); return; }
    const cheaper = (p, q) => Number(p.price) <= Number(q.price) ? p : q;
    const currency = job.currency || choices[0].currency;
    const same = choices.filter((p) => p.currency === currency);
    const initial = (same.length ? same : choices).reduce(cheaper);
    // Once shown, the selection belongs to the user. Late suggestions never change it.
    if (W.vpsPlan == null) W.vpsPlan = initial.id;
    const selected = choices.find((p) => p.id === W.vpsPlan);
    const pick = (p) => { W.vpsTerm = p.term; W.vpsPlan = p.id; draw(W); };
    if (terms.length > 1) body.push(U.seg(terms.map((term) => ({ label: termName(term), on: W.vpsTerm === term,
      pick: () => { if (term !== W.vpsTerm) { W.vpsTerm = term; W.vpsPlan = null; draw(W); } } })), { aria: t("nw.vTerm") }));
    if (!selected) {
      body.push(U.al("warning", t("nw.vMissing"), "", { btns: [pilotButton("nw.usePlan", () => pick(initial))] }));
      return;
    }
    const lowest = choices.filter((p) => p.currency === selected.currency).reduce(cheaper);
    body.push(U.field(t("nw.vPlan"), U.select(choices.map((p, i) => ({ v: String(i),
      l: (p === suggested ? "★ " : "") + planTitle(p) + " · " + priceOf(p) })),
      String(choices.indexOf(selected)), (v) => pick(choices[Number(v)]))));
    body.push(el("div", { class: "nw-plan" }, selected === suggested ? lab(t("nw.vSuggested")) : null,
      el("strong", { text: planTitle(selected) }), el("span", { text: priceOf(selected) + " · " + termName(selected.term) }),
      Number(lowest.price) === Number(selected.price) ? U.p(t("pt.cheapest")) : null));
    if (Number(lowest.price) < Number(selected.price)) body.push(U.al("plain", t("nw.less"),
      [planTitle(lowest), priceOf(lowest)].join(" · "), { btns: [pilotButton("nw.usePlan", () => pick(lowest))] }));
    if (suggested) {
      const costlier = plans.some((p) => p.term === suggested.term && p.currency === suggested.currency && Number(p.price) < Number(suggested.price));
      const reasons = arr(job.comment?.reasons).filter((r) => r === "hourly" && suggested.term === "hour" ||
        r === "memory" && suggested.ram_mb >= 2000 || r === "cheapest" && !costlier);
      const note = costlier ? t("nw.unproven") : reasons.map((r) => t("pt." + r)).join(" ");
      if (selected !== suggested || note) body.push(el("div", { class: "pt-comment" },
        selected !== suggested ? el("strong", { text: [t("nw.vSuggested"), planTitle(suggested), priceOf(suggested), termName(suggested.term)].join(" · ") }) : null,
        note ? el("span", { text: note }) : null, selected !== suggested ? pilotButton("nw.usePlan", () => pick(suggested)) : null));
    }
    if (job.provider === "adminvps") body.push(U.p(t("nw.vMemoryFilter")));
    body.push(U.p(t(job.provider === "aeza" ? job.api_exit ? "nw.hourlyHint" : "nw.vAeza" : "nw.vNoPay")));
    if (!W.vpsError) foot.push(pilotButton("nw.vSelect", () => {
      W.selectedOffer = selected;
      act("select", { plan_id: selected.id });
    }, "primary"));
  }
  // Polls never repeat mutations. Closing the dialog stops observation, not the server-side order.
  async function pilot(W, op, params = {}) {
    if (!pilotOn(W) || W.vpsBusy || streamOn()) return;
    clearTimeout(W.vpsTimer);
    const seq = ++W.seq, read = op === "status", job = W.pilot;
    const body = { op, ...params };
    if (read && batchNext(job)) {
      if (job.next_id) body.job_id = job.next_id;
    } else if (!["start", "start_hourly"].includes(op) && job) body.job_id = job.job_id;
    if (!read) {
      W.loginForRecovery = false;
      W.vpsBusy = true;
      W.vpsError = "";
      draw(W);
    }
    try {
      const result = await H.providers.pilot(body);
      if (!pilotOn(W) || seq !== W.seq) return;
      if (!result.ok || !result.job || (body.job_id && body.job_id !== result.job.job_id)) throw { code: result.code || "stale" };
      const next = result.job;
      if (batchNext(job) && job.batch_id && next.batch_id !== job.batch_id) throw { code: "stale" };
      if (job && next.job_id !== job.job_id) {
        W.vpsTerm = W.vpsPlan = W.selectedOffer = null;
        W.vpsConsent = W.dnsConsent = W.ipCheck = W.renewConsent = false;
      }
      const approvalContext = (j) => JSON.stringify([j.quote, j.host, j.host_key, j.mode, j.domain, j.provider, j.account_id, j.product, j.count, j.api_exit]);
      const changed = !read || W.vpsError || JSON.stringify(job) !== JSON.stringify(next);
      if (!job || job.approval_id !== next.approval_id || job.state !== next.state ||
          approvalContext(job) !== approvalContext(next)) W.vpsConsent = W.dnsConsent = W.ipCheck = W.renewConsent = false;
      if (changed) W.pilot = next;
      W.vpsBusy = false;
      W.vpsError = "";
      if (changed) draw(W);
    } catch (e) {
      if (!pilotOn(W) || seq !== W.seq) return;
      W.vpsBusy = false;
      W.vpsConsent = W.dnsConsent = W.ipCheck = W.renewConsent = false;
      W.loginForRecovery = op === "recover" && ["login_required", "captcha_required"].includes(e.code);
      W.vpsError = read ? t("nw.vOffline") : pilotError(e.code);
      draw(W);
      if (!job && !read) return loadPartners(W);
    }
    if (pilotOn(W) && needsStatus(W.pilot)) W.vpsTimer = setTimeout(() => pilot(W, "status"), 1300);
  }
  function pilotView(W, body) {
    const job = W.pilot, close = () => W.d.close();
    if (streamOn()) { body.push(U.p(t("nw.noStream"))); return [pilotButton("c.close", close)]; }
    if (!job) { body.push(busyLine(t("nw.vCatalog"))); return [pilotButton("nw.vMin", close)]; }
    const { state, step, job_id, approval_id, quote } = job;
    const active = pilotActive(job), aeza = job.provider === "aeza", product = productOf(job);
    const service = () => H.login(job.provider, job.account_id, () => {
      if (pilotOn(W) && W.pilot?.job_id === job_id) pilot(W, "status");
    }, { mode: "browse", section: "services" });
    const foot = [pilotButton(active ? "nw.vMin" : "c.close", close)];
    // status without a job ID returns the latest order across all accounts.
    // Only an explicit transition may leave the profile selected by the owner.
    if (differentProfile(W, job)) {
      const selected = [HOSTERS[W.provider], W.profile].filter(Boolean).join(" · ");
      const name = [HOSTERS[job.provider], job.account_id].filter(Boolean).join(" · ");
      body.push(U.al("warning", t("nw.otherOrder", { name, selected }), ""));
      if (job_id && HOSTERS[job.provider] && job.account_id) foot.push(pilotButton("nw.openOrder", () => {
        if (!pilotOn(W) || W.pilot !== job || streamOn()) return;
        clearTimeout(W.vpsTimer);
        W.provider = job.provider; W.profile = job.account_id; W.pilotId = job_id;
        W.pilot = W.vpsPlan = W.vpsTerm = W.selectedOffer = null;
        W.vpsConsent = W.dnsConsent = W.ipCheck = W.renewConsent = false;
        W.ipDefaultFor = "";
        loadPartners(W);
      }));
      return foot;
    }
    const who = [HOSTERS[job.provider], job.account_id, job.name].filter(Boolean).join(" · ");
    body.push(el("strong", { class: "nw-pilot-name", text: who }));
    const pro = job.mode === "pro";
    body.push(el("div", { class: "nw-work", text: [productLabel(job), pro && job.domain,
      job.count > 1 && t("nw.batch", { position: job.position, count: job.count }), job.country,
      job.max_price && t("nw.max", { price: job.max_price + " " + job.currency }), "#" + job_id].filter(Boolean).join(" · ") }));
    const act = (op, extra) => {
      if (W.pilot !== job || W.vpsBusy || streamOn() || W.vpsError) return;
      pilot(W, op, extra);
    };
    if (W.vpsError) body.push(U.al("warning", W.vpsError, ""));
    if (W.vpsBusy) { body.push(busyLine(t("nw.working"))); return foot; }
    const prepay = !job.paid_risk && !job.order_id && !job.confirmed && !job.accepted;
    if (!W.vpsError && active && (state === "trust" || (prepay && state !== "ip_wait"))) {
      foot.push(pilotButton(state === "trust" ? "nw.vDecline" : state === "awaiting" ? "pt.decline" : "nw.vCancel", () => act("cancel")));
    }
    if (["choose", "funding", "ip_wait"].includes(state) && job.expires_at) body.push(deadline(W, job.expires_at));
    if (state === "failed" && job.reviewed) body.push(U.p(t("nw.manualNow")));
    else if (state === "recoverable") {
      if (job.reviewed) body.push(U.p(t("nw.manualNow")));
      else {
        const recheck = job.node_id && ["check_failed", "protection_failed"].includes(job.code);
        body.push(U.al("warning", t(recheck ? "nw.paidNode" : "nw.paid"), t(recheck ? "nw.recheckNote" : "nw.noBuy")),
          U.kv([{ k: t("nw.vOrderIdLabel"), v: job.order_id || job.name, wrap: true },
            job.host ? { k: t("nw.addr"), v: job.host, mono: true } : null,
            quote?.renewal ? { k: t("nw.renewal"), v: quoteCost(quote) + " · " + termName(quote.term) } : null,
            job.next_check ? { k: t("nw.nextCheck"), v: new Date(job.next_check * 1000).toLocaleString() } : null].filter(Boolean)));
        if (job.code && !W.loginForRecovery) body.push(U.p(pilotError(job.code)));
        if (pro && job.host && ["dns_pending", "dns_unavailable", "dns_conflict"].includes(job.code))
          body.push(U.kv([{ k: "A", v: job.domain + " → " + job.host, mono: true, wrap: true }]), U.p(t("nw.dnsRetry")));
        body.push(pilotButton("nw.service", service), pilotButton("nw.manual", async () => {
          if (await H.confirm({ title: t("nw.manual"), text: t("nw.manualWarn"), okLabel: t("nw.manualOk") })) act("reviewed");
        }));
        if (job.host) body.push(pilotButton("nw.toSsh", () => { close(); H.openSsh(job.host); }));
        if (W.loginForRecovery || job.code === "login_required" && !recheck) {
          const recover = () => {
            if (pilotOn(W) && W.pilot?.job_id === job_id && paidStop(W.pilot)) pilot(W, "recover");
          };
          foot.push(job.api_exit ? pilotButton("nw.connectApi", () => H.connectAeza(job.account_id, recover), "primary") :
            pilotButton("nw.login", () => H.login(job.provider, job.account_id, recover, { mode: "wizard" }), "primary"));
        } else if (W.vpsError) foot.push(pilotButton("c.retry", () => pilot(W, "status")));
        else foot.push(pilotButton(recheck ? "nw.recheck" : "pt.resume", () => act("recover"), "primary"));
      }
    } else if (state === "login" || state === "ready") {
      const resume = () => {
        if (pilotOn(W) && W.pilot?.job_id === job_id && ["login", "ready"].includes(W.pilot.state)) pilot(W, "resume");
      };
      body.push(U.p(t(job.api_exit ? "nw.hourlyHint" : "nw.vNoPay")));
      if (state === "ready") foot.push(pilotButton("nw.vStart", resume, "primary"));
      else foot.push(job.api_exit ? pilotButton("nw.connectApi", () => H.connectAeza(job.account_id, resume), "primary") :
        pilotButton("nw.login", () => H.login(job.provider, job.account_id, resume, { mode: "wizard" }), "primary"));
    } else if (state === "funding") {
      const retry = () => {
        if (pilotOn(W) && W.pilot?.job_id === job_id && W.pilot.state === "funding" && !W.vpsError)
          pilot(W, "retry_funding");
      };
      body.push(U.al("warning", t("pb.pending"), t("pb.funding", { time: pilotTime(job.expires_at) })));
      if (priced(quote)) body.push(U.kv([{ k: t("nw.vPlan"), v: planTitle(quote), wrap: true },
        { k: t(job.api_exit ? "nw.aeFirst" : "nw.vTotal"), v: priceOf(quote) }]));
      if (!W.vpsError) {
        body.push(pilotButton("pb.recheck", retry));
        foot.push(pilotButton("pb.methods", () => H.billing(job.provider, job.account_id, { quote, retry }), "primary"));
      }
    } else if (state === "ip_wait") {
      const narrow = job.ip_check?.verdict === "ok" && !job.ip_check.cached && !(job.ip_check.regions >= 3);
      body.push(U.al("warning", t("nw.aePaused"), t(!job.api_exit ? "nw.ipHold" : narrow ? "nw.aeRegions" : "nw.aePending")));
      if (job.next_check) body.push(U.p(t("nw.nextAt", { time: pilotTime(job.next_check) })));
      if (!job.api_exit && !W.vpsError) body.push(pilotButton("nw.ignoreIp", async () => {
        if (await H.confirm({ title: t("nw.ignoreIp"), text: t("nw.ipWarn"), okLabel: t("nw.ipOk"), danger: true }))
          act("continue_ip", { accept: true });
      }));
      if (!W.vpsError) foot.push(pilotButton("nw.vDecline", () => act("cancel")),
        pilotButton("nd.iwAgain", () => act("retry_ip"), "primary"));
    } else if (state === "running") {
      body.push(busyLine(t(step === "order" ? job.order_id || job.accepted ? "pt.accepted" :
        job.confirmed || job.paid_risk ? "pt.approved" : "pt.verifyTotal" : pilotSteps[step] || "nw.working")));
      const current = job.selected_offer || W.selectedOffer;
      if (current && !quote) body.push(U.p([planTitle(current), priceOf(current), t("pt.unconfirmed")].join(" · ")));
    } else if (state === "choose") {
      if (job.auto_pick) body.push(busyLine(t("nw.picking")));
      else offerChoice(W, body, foot, job, act);
    } else if (state === "awaiting" && aeza && !job.api_exit) {
      body.push(U.p(t("nw.vAeza")));
    } else if (state === "awaiting" || state === "trust") {
      const trust = state === "trust", hourly = !trust && job.api_exit === true;
      if (!trust && W.ipDefaultFor !== job.job_id + ":" + approval_id) {
        W.ipDefaultFor = job.job_id + ":" + approval_id;
        W.ipCheck = !!H.ipTerms && !!job.auto_pick;
      }
      const accepted = () => W.vpsConsent && (trust || !pro || W.dnsConsent) && (!hourly || (W.ipCheck && W.renewConsent));
      const validMode = pro ? validDomain(job.domain) && (job.count ?? 1) === 1 : !job.domain && (!job.mode || job.mode === "lite");
      const valid = approval_id && (trust ? job.host && /^SHA256:[a-zA-Z0-9+/]{43}=?$/.test(job.host_key) : prepay && validMode && priced(quote) && quote.os && (quote.name || job.name) &&
        (!hourly || (quote.term === "hour" && validMoney(quote.renewal) && validMoney(quote.estimate))));
      if (!valid) body.push(U.al("warning", t("nw.vInvalid"), ""));
      else {
        const heading = el("div", { class: "hp-bar" }, trust ? null : lab(t("pt.waitDecision")));
        body.push(heading);
        if (trust) {
          body.push(U.al("warning", t("nw.vFingerprint"), t("nw.vTrustHint")), U.kv([
            { k: t("nw.addr"), v: job.host, mono: true, wrap: true },
            { k: "SHA256", v: job.host_key, mono: true, wrap: true, copy: job.host_key }]));
        } else {
          body.push(paymentSummary(job, hourly));
          if (pro) body.push(U.p(dnsHint(job.provider)));
          if (job.auto_pick && job.comment?.plan === quote.label) {
            const reasons = arr(job.comment.reasons).filter((r) => r === "hourly" && hourly ||
              r === "memory" && quote.ram_mb >= 2000 || r === "cheapest");
            if (reasons.length) body.push(el("div", { class: "pt-comment" }, el("strong", { text: t("pt.comment") }),
              el("span", { text: reasons.map((r) => t("pt." + r)).join(" ") })));
          }
          const promo = { applied: "nw.applied", rejected: "nw.rejected" };
          if (!hourly) body.push(U.p(t(promo[quote.promo] || "nw.noDiscount")));
          body.push(U.al("warning", t("nw.vPayNote"), [hourly ? t("nw.aeBilling", { rate: quote.renewal, currency: quote.currency }) :
            t("nw.autoProduct", { product: productLabel(job) }), t("nw.autoProtect")].join(" ")));
        }

        const confirm = U.btn(trust ? t("nw.vTrust") : t("nw.vPay", { amount: priceOf(quote) }), "primary", () => {
          if (!accepted() || (job.expires_at && Date.now() >= job.expires_at * 1000)) return pilot(W, "status");
          const consent = pro ? { dns_consent: true } : {};
          if (hourly) act("approve_hourly", { ...consent, approval_id, accept_terms: true, ip_consent: true, auto_renew: true });
          else act(trust ? "trust" : "approve", trust ? { approval_id } : { ...consent, approval_id, accept_terms: true, ip_consent: !!W.ipCheck });
        }, { md: true });
        const blocked = () => !accepted() || !!W.vpsError || (job.expires_at && Date.now() >= job.expires_at * 1000);
        confirm.disabled = !!blocked();
        if (job.expires_at) heading.append(deadline(W, job.expires_at, confirm));
        const toggle = (button) => {
          const value = button.getAttribute("aria-checked") !== "true";
          button.setAttribute("aria-checked", String(value));
          return value;
        };
        // Auto-selection is a preference. Permission comes from the unchecked terms box.
        const terms = hourly || W.ipCheck ? "nw.termsWithIp" : "nw.terms";
        body.push(U.check([{ title: trust ? t("nw.vVerified") : t(terms, { names: TITLE[product] }), on: !!W.vpsConsent,
          pick: (_, b) => { W.vpsConsent = toggle(b); confirm.disabled = !!blocked(); } },
          pro && !trust ? { title: t(job.provider === "cloudvps" ? "nw.dnsSelf" : "nw.dnsAllow", { domain: job.domain }), on: !!W.dnsConsent,
            pick: (_, b) => { W.dnsConsent = toggle(b); confirm.disabled = !!blocked(); } } : null,
          hourly ? { title: t("nw.aeRenew"), on: !!W.renewConsent,
            pick: (_, b) => { W.renewConsent = toggle(b); confirm.disabled = !!blocked(); } } : null,
          !trust && H.ipTerms ? { title: t(hourly ? "nw.aeProbe" : "nd.iwOptional"), desc: t(hourly ? "nw.aeShare" : "nw.ipOptional"), on: !!W.ipCheck,
            pick: (_, b) => {
              W.ipCheck = toggle(b);
              if (!hourly) { W.vpsConsent = false; draw(W); }
              else confirm.disabled = !!blocked();
            } } : null]));
        if (!trust && H.ipTerms) body.push(H.ipTerms());
        foot.push(confirm);
      }
    } else if (state === "done") {
      if (job.has_next) body.push(busyLine(t("nw.nextVps")));
      const complete = job.code === "linked" && job.shield_ok === true && job.goinstall_ok === true && job.traffic_ok === true;
      body.push(U.al(complete ? "success" : "warning", t(complete ? "nw.vDone" : "nw.unverified"), [job.host, job.node_id, Number.isInteger(job.exits_count) && t("nw.vExits", { n: job.exits_count })].filter(Boolean).join(" · ")));
      if (!job.has_next && typeof job.node_id === "string" && /^n-[0-9a-f]{8}$/.test(job.node_id)) {
        const host = H;
        foot.push(pilotButton("nw.openNode", () => {
          if (cur !== W || W.pilot !== job) return;
          close();
          open(host, { node: job.node_id, host: typeof job.host === "string" ? job.host : "" });
        }, "primary"));
      }

    } else if (state === "cancelled") body.push(U.p(t("nw.vCancelled")));
    else if (state === "review") {
      if (needsReview(job)) {
        body.push(U.al("warning", t("nw.vUncertain"), t("nw.vReviewHint")));
        if (W.vpsError) foot.push(pilotButton("c.retry", () => pilot(W, "status")));
        else foot.push(pilotButton("nw.vReviewed", () => act("reviewed"), "primary"));
      } else body.push(U.p(t("nw.vChecked")));
    } else if (aeza && !job.api_exit && job.code === "not_available") body.push(U.p(t("nw.vAeza")));
    else {
      body.push(U.al("warning", t("nw.failed"), pilotError(job.code)));
      if (job.code === "no_match" && !job.paid_risk) foot.push(pilotButton("nw.editFilters", () => {
        W.pilot = W.pilotId = W.vpsPlan = W.vpsTerm = W.selectedOffer = null;
        W.provider = job.provider; W.profile = job.account_id; W.filtersOpen = true;
        W.criteria = { product, mode: job.mode || "lite", domain: job.domain, manual: !job.auto_pick, country: job.country || "", budget: job.max_price || "", currency: job.currency || "RUB", count: String(job.count || 1) };
        loadPartners(W);
      }));
    }
    if (job.node_id || state === "done") {
      if (job.goinstall_ok === true) body.push(U.p(t("nw.goOk")));
      else if (job.goinstall_ok === false) body.push(U.p(t("nw.goMissing")));
      if (job.shield_ok === true && job.code !== "protection_failed") body.push(U.p(t("nw.shieldOk")));
      else if (state === "done" && (job.shield_ok === false || job.code === "protection_failed")) body.push(U.p(t("nw.protectionFailed")));
      body.push(U.p(t(job.traffic_ok === true ? "nw.trafficOk" : job.traffic_ok === false ? "nw.trafficBad" : "nw.trafficUnknown")));
    }
    if (!active && !job.reviewed && job.paid_risk && state !== "done" && state !== "review" && state !== "recoverable") {
      body.push(U.al("warning", t(job.order_id || job.host ? "nw.vPurchased" : "nw.vRisk"), job.host || ""));
    }
    if (active && !["login", "ready", "funding"].includes(state) && H.viewer) body.push(pilotButton("nw.vWatch", () => {
      if (pilotOn(W) && !streamOn()) H.viewer(job_id, "pilot", HOSTERS[job.provider]);
    }));
    if (job.code === "payment_required" && state === "failed" && !job.paid_risk)
      body.push(pilotButton("pb.methods", () => H.billing(job.provider, job.account_id, { quote })));
    if (job.api_exit && job.paid_risk && state === "done") body.push(U.p(t("nw.aeWatch")));
    if (job.api_exit && job.paid_risk && !active && state !== "done") body.push(U.al("warning", t("nw.aeBillingCheck"), ""));
    if (job.ip_check && H.ipReport) body.push(H.ipReport(job.ip_check));
    if (job.order_id && state !== "recoverable") body.push(U.p(t("nw.vOrderId", { id: job.order_id })));
    if (arr(job.events).length) body.push(el("details", { class: "hp-help", open: W.logOpen, ontoggle: (e) => {
      if (e.target.isConnected) W.logOpen = e.target.open;
    } }, el("summary", { text: t("nw.vSteps") }), job.events.filter((e) => Object.prototype.hasOwnProperty.call(pilotSteps, e.step)).map((e) =>
      el("div", { class: "hp-step" }, el("time", { text: pilotTime(e.ts) }), t(e.step === "order" ? "pt.verifyTotal" : pilotSteps[e.step])))));
    if (active) body.push(U.p(t("nw.vReturn")));
    return foot;
  }
  function useSsh(W) {
    if (W.browser) W.seq += 1;
    clearTimeout(W.vpsTimer);
    clearTimeout(W.deadlineTimer);
    W.browser = false;
    draw(W);
  }
  function accountState(W, data) {
    const id = W.provider, aeza = id === "aeza";
    const rows = list => list.filter(s => s.provider === id && typeof s.account_id === "string" && /^[a-z][a-z0-9_-]{0,39}$/.test(s.account_id));
    const sessions = rows(data.sessions), web = aeza ? rows(data.web) : sessions;
    const profiles = [...new Set([...web, ...sessions].map(s => s.account_id))];
    const active = (list, key) => list.some(s => s.account_id === key && s.status === "active");
    // Never silently switch to another account if a previously chosen profile expired.
    const key = W.profile || profiles.find(k => active(web,k) || active(sessions,k)) || profiles[0] || "default";
    if (!profiles.includes(key)) profiles.push(key);
    const paused = sessions.some(s => s.account_id === key && s.enabled === false);
    return { key, profiles, api: aeza && active(sessions,key), signedIn: active(web,key), paused };
  }
  async function loadPartners(W) {
    if (cur !== W || !W.browser) return;
    const seq = ++W.seq;
    W.partners = null;
    W.chatError = false;
    draw(W);
    try {
      let data;
      if (!W.pilotId) {
        const doc = await H.providers.list();
        if (cur !== W || seq !== W.seq) return;
        const ids = Object.keys(HOSTERS).filter(id => arr(doc.partners).some(p => p.id === id));
        if (!ids.length || W.provider && !ids.includes(W.provider)) throw new Error();
        data = { ids, sessions: arr(doc.sessions), web: arr(doc.web_sessions) };
        if (!W.provider) {
          const ready = (id, allowPaused) => {
            const st = accountState({ provider: id, profile: "" }, data);
            return (st.signedIn || st.api) && (allowPaused || !st.paused);
          };
          W.provider = ids.find((id) => ready(id, false)) || ids.find((id) => ready(id, true)) || ids[0];
        }
      }
      const account = data && accountState(W,data);
      if (account) W.profile = account.key;
      if (W.newVps && !streamOn() && (W.pilotId || account.signedIn || account.api)) {
        const result = await H.providers.pilot(W.pilotId ? { op: "status", job_id: W.pilotId } : { op: "status" });
        if (cur !== W || seq !== W.seq) return;
        if (W.pilotId && result.job?.job_id !== W.pilotId) throw new Error();
        if (needsStatus(result.job) || paidStop(result.job) || needsReview(result.job) || (W.pilotId && result.job?.job_id === W.pilotId)) {
          W.pilot = result.job;
          W.vpsError = "";
          draw(W);
          if (needsStatus(W.pilot)) W.vpsTimer = setTimeout(() => pilot(W, "status"), 1300);
          return;
        }
        W.pilotId = "";
      }
      W.partners = data;
    } catch (e) {
      if (cur !== W || seq !== W.seq) return;
      W.partners = false;
    }
    draw(W);
  }
  function browserStep(W, body) {
    const ssh = U.btn(t("nw.toSsh"), "tertiary", () => useSsh(W), { md: true });
    if (streamOn()) {
      body.push(U.p(t("nw.noStream")));
      return [ssh];
    }
    const data = W.partners;
    if (!data) {
      body.push(data === false ? U.al("warning", t("err.loadFailed"), "", {
        btns: [U.btn(t("c.retry"), "tertiary", () => loadPartners(W))] }) : busyLine(t("nw.working")));
      return [ssh];
    }
    const id = W.provider, aeza = id === "aeza";
    const {key, profiles, api, signedIn, paused} = accountState(W, data);
    W.profile = key;
    const redraw = () => { W.vpsError = ""; loadPartners(W); };
    const status = signedIn ? t("pt.connected") : api ? "API · " + t("pt.connected") : "";
    body.push(U.field([t("nw.provider"), status].filter(Boolean).join(" · "), U.select(data.ids.map((v) => ({ v, l: HOSTERS[v] })), id,
      (v) => {
        if (W.criteria && !W.criteria.budget) W.criteria.currency = v === "cloudvps" ? "BYN" : "RUB";
        W.provider = v; W.profile = ""; redraw();
      })));
    if (profiles.length > 1 || key !== "default") body.push(U.field(t("nw.profile"),
      U.select(profiles.map((v) => ({ v, l: v })), key, (v) => { W.profile = v; redraw(); })));
    const refresh = () => {
      if (cur === W && W.browser && W.provider === id && W.profile === key && !streamOn()) loadPartners(W);
    };
    const signIn = () => H.login(id, key, refresh, {mode:"wizard"});
    if (!signedIn && !api) {
      body.push(U.p(t("nw.firstLogin", {provider:HOSTERS[id]})),
        el("div", { class: "nw-ssh-alt" }, U.btn(t("nw.haveServerSsh"), "link", () => useSsh(W))));
      return [pilotButton("c.cancel", () => W.d.close()), pilotButton("nw.join", signIn, "primary")];
    }
    body.push(U.seg([true, false].map((create) => ({ label: t(create ? "nw.newVps" : "nw.haveVps"),
      on: W.newVps === create, pick: () => {
        if (W.newVps === create) return;
        W.newVps = create;
        redraw();
      } })), { aria: t("nw.task") }));
    if (W.newVps) {
      if (paused) {
        body.push(U.al("warning", t("nw.profilePaused"), ""));
        if (!aeza) return [pilotButton("c.cancel", () => W.d.close())];
      }
      const criteria = settings(W, body, id);
      if (H.billing) body.push(U.btn(t("pb.methods"), "link", () => H.billing(id, key)));
      const seq = W.seq;
      const startPilot = () => {
        if (!pilotOn(W) || seq !== W.seq || W.provider !== id || W.profile !== key || streamOn()) return;
        const prefs = criteria(!aeza);
        if (prefs) pilot(W, "start", { provider: id, account_id: key, ...prefs });
      };
      const enter = () => { if (criteria(!aeza)) H.login(id, key, startPilot, { mode: "wizard" }); };
      if (aeza) {
        if (W.vpsError) body.push(U.al("warning", W.vpsError, ""));
        body.push(U.p(t("nw.aeIntro")));
        if (!api) body.push(U.p(t("nw.vAeza")));
        const start = () => {
          const prefs = criteria();
          if (prefs && pilotOn(W) && seq === W.seq && W.provider === id && W.profile === key && !streamOn())
            pilot(W, "start_hourly", { account_id: key, ...prefs });
        };
        if (paused) return [pilotButton("nw.aeBrowser", signedIn ? startPilot : enter, "primary")];
        return [pilotButton("nw.aeBrowser", signedIn ? startPilot : enter),
          api ? pilotButton("nw.aeStart", start, "primary") : pilotButton("nw.connectApi", () => { if (criteria()) H.connectAeza(key, start); }, "primary")];
      }
      if (W.vpsError) body.push(U.al("warning", W.vpsError, ""));
      body.push(U.p(t(W.criteria.manual ? "nw.vNoPay" : "nw.vIntro")));
      return [pilotButton("nw.vRelogin", signIn), pilotButton("nw.vStart", startPilot, "primary")];
    }
    const login = U.btn(t("nw.login"), "tertiary", signIn, { md: true });
    login.title = t("nw.privateLogin");
    if (aeza && !api && H.connectAeza) body.push(U.al("plain", t("nw.apiTitle"), t("nw.apiHint"), {
      btns: [U.btn(t("nw.connectApi"), "tertiary", () => H.connectAeza(key, refresh))] }));
    const hint = aeza ? (api ? "nw.apiReady" : "nw.webReady") : "nw.checkReady";
    body.push(U.al("plain", t(hint), t("nw.handoffHint"), { btns: signedIn ? [] : [login] }));
    if (W.chatError) body.push(U.al("warning", t("nw.chatBusy"), ""));
    const check = aeza && !api ? "nw.manualTask" : "nw.checkTask";
    const text = [t(check, { provider: HOSTERS[id], profile: key }), t("nw.existingTask"), t("nw.taskLimit")].join(" ");
    body.push(el("details", { class: "hp-help" }, el("summary", { text: t("nw.preview") }), U.p(text)));
    const handoff = () => {
      if (streamOn() || cur !== W || !W.d.box.isConnected) return;
      const chat = window.KaskadAiPopup;
      if (chat && chat.handNodeToAi && chat.handNodeToAi(text, t("nw.toSsh"))) W.d.close();
      else { W.chatError = true; draw(W); }
    };
    return [ssh, U.btn(t("nw.toChat"), "primary", handoff, { md: true })];
  }
  function draw(W) {
    if (!W.d.box.isConnected) return;
    clearTimeout(W.deadlineTimer);
    if (!W.st || W.st.step !== "password") W.pwShow = false;        // «Показать» lives on the password step only
    const n = stepOf(W);
    const host = n > 1 ? hostOf(W) : "";
    if (W.subEl && W.subTo !== host) { W.subTo = host; W.subEl.textContent = host; }   // what was written, not the masked text
    if (W.subEl && W.subEl.hidden !== !host) W.subEl.hidden = !host;
    const showStrip = !(W.byNode && (!W.node || ["access", "ack", "done"].indexOf(W.node.step) >= 0));
    const body = [];
    if (W.methods && !W.st && !W.sid && !W.busyHost && !W.pilot && !W.vpsBusy) {
      body.push(U.seg([{ label: t("nw.ssh"), on: !W.browser, pick: () => useSsh(W) },
        { label: t("nw.browser"), on: !!W.browser, pick: () => {
          if (W.starting || W.browser) return;
          W.browser = true;
          loadPartners(W);
        } }], { aria: t("nw.method") }));
    }
    if (!W.browser && showStrip) body.push(strip(n, takingOf(W)));
    let foot = [];
    if (W.pilot || W.vpsBusy) { W._focusKey = "pilot"; foot = pilotView(W, body); }
    else if (W.browser) { W._focusKey = "browser"; foot = browserStep(W, body); }
    else if (n === 1) foot = step1(W, body);
    else if (n === 2) { W._focusKey = "s2"; foot = step2(W, body); }
    else { W._focusKey = "s3"; foot = step3(W, body); }
    const kids = body.filter(Boolean), feet = (foot || []).filter(Boolean), last = W.last || { body: null, foot: null };
    W.last = { body: kids.map(snap), foot: feet.map(snap) };         // this frame as built — before the screen (stream) changes it
    PEND = [];
    const ak = W.d.body.childNodes, af = W.d.foot.childNodes;       // body and foot hold what draw put there: the same count
    // Browser actions capture a profile. Two different profiles can have identical labels.
    if (!W.browser && ak.length === kids.length && af.length === feet.length && sameKids(ak, last.body, kids) && sameKids(af, last.foot, feet)) {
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
    if (W.pilot && !needsStatus(W.pilot)) W.reveal?.();
    // Н-138 (круг 16): окно показывает отказ ноды (неверный пароль) — метка «нужна помощь» в шапке о том же не горит
    if (refusedHost() && H.onRefused) H.onRefused();
  }
  // адрес ноды, отказ которой сейчас на экране окна этой вкладки, иначе "". REV-R16 B: отказ «нода уже есть» /
  // «продукт уже стоит» (flow._same_host) говорит о другой ноде того же адреса, а не о ней — её «нужна помощь» остаётся
  const NOT_HERS = ["E_NODE_PRESENT", "E_PRODUCT_PRESENT"];
  const refusedHost = () => (cur && cur.d.box.isConnected && cur.st && cur.st.step === "refused" ? (NOT_HERS.indexOf(String(cur.st.code || "")) < 0 ? String(hostOf(cur) || "") : "") : "");

  // Smart SSH target parser for real-world pasted strings (ssh commands, user@host, host:port, [ipv6]:port, URLs)
  function parseSshTarget(raw) {
    const rawStr = String(raw || "");
    const orig = rawStr.trim();
    const clean = orig.replace(/^[`'"\s]+|[`'"\s]+$/g, "");
    const out = { host: clean, port: null, user: "", parsed: false };
    if (!clean) return out;
    let s = clean, port = null, user = "", parsed = false;
    const validPort = (p) => /^\d{1,5}$/.test(p) && Number(p) >= 1 && Number(p) <= 65535;
    const promptM = /^[$#]\s+(ssh\b[\s\S]*)$/i.exec(s);
    if (promptM) { s = promptM[1]; parsed = true; }
    if (/^ssh(?:\s+|$)/i.test(s) && /\s/.test(s)) {
      const toks = s.split(/\s+/).slice(1);
      const ARG_FLAGS = new Set(["-B", "-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-m", "-O", "-o", "-P", "-Q", "-R", "-S", "-W", "-w"]);
      let target = "";
      for (let i = 0; i < toks.length; i++) {
        const tok = toks[i];
        if (tok === "-p") {
          if (i + 1 >= toks.length || !validPort(toks[i + 1])) return out;
          port = String(Number(toks[i + 1]));
          i += 1;
        } else if (/^-p.+$/.test(tok)) {
          const p = tok.slice(2);
          if (!validPort(p)) return out;
          port = String(Number(p));
        } else if (tok === "-l" && i + 1 < toks.length) {
          user = toks[i + 1];
          i += 1;
        } else if (/^-l.+$/.test(tok)) {
          user = tok.slice(2);
        } else if (ARG_FLAGS.has(tok)) {
          i += 1;
        } else if (tok === "--") {
          if (i + 1 < toks.length && !target) target = toks[i + 1];
          break;
        } else if (tok.startsWith("-")) {
          /* boolean or attached-arg flag */
        } else if (!target) {
          target = tok;
        }
      }
      if (target) {
        s = target.replace(/^[`'"]+|[`'"]+$/g, "");
        parsed = true;
      }
    }
    const schemeM = /^(ssh|sftp|https?):\/\//i.exec(s);
    if (schemeM) {
      const proto = schemeM[1].toLowerCase();
      const sshProto = proto === "ssh" || proto === "sftp";
      try {
        const u = new URL(s);
        if (u.hostname) {
          if (sshProto && u.port && !validPort(u.port)) return out;
          if (sshProto && u.username && !user) user = decodeURIComponent(u.username);
          if (sshProto && u.port && !port) port = String(Number(u.port));
          s = u.hostname.replace(/^\[|\]$/g, "");
          parsed = true;
          return { host: s, port, user, parsed };
        }
      } catch (e) {
        if (sshProto) return out;
      }
    }
    const at = s.indexOf("@");
    if (at > 0 && at < s.length - 1 && !/\s/.test(s)) {
      const u = s.slice(0, at), rest = s.slice(at + 1);
      if (/^[A-Za-z0-9._-]+$/.test(u) && rest) {
        if (!user) user = u;
        s = rest;
        parsed = true;
      }
    }
    const br = /^\[([0-9a-fA-F:]+(?:%[^\]]+)?)\](?::(\d+))?$/.exec(s);
    if (br) {
      if (br[2] !== undefined) {
        if (!validPort(br[2])) return out;
        if (!port) port = String(Number(br[2]));
      }
      s = br[1];
      parsed = true;
      return { host: s, port, user, parsed };
    }
    const colons = (s.match(/:/g) || []).length;
    if (colons === 1) {
      const hp = /^([^:\s]+):(\d+)$/.exec(s);
      if (hp && hp[1].indexOf(".") >= 0) {
        if (!validPort(hp[2])) return out;
        s = hp[1];
        if (!port) port = String(Number(hp[2]));
        parsed = true;
      }
    }
    return { host: s, port, user, parsed: parsed || s !== rawStr };
  }
  function applySshTarget(W, raw, inp, fromBulk) {
    const r = parseSshTarget(raw);
    const prevUser = W.sshUser || "", prevPort = W.port, prevOther = W.other;
    W.host = r.host;
    if (r.port) {
      W.port = r.port;
      if (r.port !== "22") W.other = true;
    }
    const nonRoot = r.user && r.user.toLowerCase() !== "root" ? r.user : "";
    if (nonRoot) W.sshUser = nonRoot;
    else if (fromBulk || r.user || !r.host || r.parsed) W.sshUser = "";
    if (inp && (r.parsed || !r.host) && inp.value !== r.host) {
      inp.value = r.host;
      inp._kv = r.host;
    }
    W._prevAddr = inp && inp.value !== undefined ? String(inp.value) : W.host;
    return W.sshUser !== prevUser || W.port !== prevPort || W.other !== prevOther;
  }

  // ── шаг 1 «Подключение» (Н-1…Н-4) ──
  function step1(W, body) {
    const st = W.st;
    const cancel = U.btn(t("c.cancel"), "tertiary", () => W.d.close(), { md: true });
    if (!st || FINAL.indexOf(st.step) >= 0) {
      let go = null;
      const isBulk = (a, b) => {
        if (Math.abs(b.length - a.length) > 1) return true;
        let i = 0; while (i < a.length && i < b.length && a[i] === b[i]) i++;
        let j = 0; while (j < a.length - i && j < b.length - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
        return Math.max(a.length, b.length) - i - j > 1;
      };
      const refocusAddr = () => {
        const next = W.d && W.d.body && typeof W.d.body.querySelector === "function" ? W.d.body.querySelector('[data-nw-addr="1"]') : null;
        if (next && next.isConnected && typeof next.focus === "function") next.focus();
      };
      const addr = U.input({ ph: t("nw.addrPh"), value: W.host, mono: true, aria: t("nw.addr"), onInput: (v, inp) => {
        const prev = typeof W._prevAddr === "string" ? W._prevAddr : String(W.host || "");
        const bulk = !!W._pasting || isBulk(prev, v);
        W._pasting = false;
        const elAddr = inp || addr;
        const hadFocus = typeof document !== "undefined" && document.activeElement === elAddr;
        let changed = false;
        if (bulk && typeof applySshTarget === "function") {
          changed = applySshTarget(W, v, elAddr, true);
        } else {
          W.host = v.trim();
          elAddr._kv = W.host;
          if (!W.host && W.sshUser) { W.sshUser = ""; changed = true; }
        }
        W._prevAddr = elAddr.value !== undefined ? String(elAddr.value) : W.host;
        if (go) go.disabled = !W.host || !!W.dropping;
        if (changed) { draw(W); if (hadFocus) refocusAddr(); }
      }, onEnter: () => { if (go && !go.disabled) go.click(); } });
      if (typeof addr.setAttribute === "function") addr.setAttribute("data-nw-addr", "1");
      if (typeof addr.addEventListener === "function") {
        addr.addEventListener("paste", () => {
          W._pasting = true;
          setTimeout(() => { W._pasting = false; }, 0);
        });
        addr.addEventListener("blur", (ev) => {
          if (typeof applySshTarget !== "function") return;
          if (ev && ev.relatedTarget && W.d && W.d.foot && typeof W.d.foot.contains === "function" && W.d.foot.contains(ev.relatedTarget)) return;
          const changed = applySshTarget(W, addr.value, addr, false);
          W._prevAddr = addr.value !== undefined ? String(addr.value) : W.host;
          if (go) go.disabled = !W.host || !!W.dropping;
          if (changed) draw(W);
        });
      }
      body.push(U.field(t("nw.addr"), addr, { hint: W.sshUser ? t("nw.sshRootHint", { user: W.sshUser }) : t("nw.addrHint") }));
      const other = U.btn(t(W.other ? "nw.otherHide" : "nw.other"), "link", () => { W.other = !W.other; draw(W); });
      other.setAttribute("aria-expanded", String(W.other));
      body.push(el("div", {}, other));
      if (W.other) {                                                // Н-4; «Вставлю команду сам» — с частью M
        body.push(U.field(t("nw.port"), U.input({ value: W.port, num: true, im: "numeric", max: 5, aria: t("nw.port"), onInput: (v, inp) => { W.port = v.trim(); if (inp) inp._kv = W.port; } })));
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
      if (W._focusKey !== "s1-addr") {
        W._focusKey = "s1-addr";
        setTimeout(() => {
          if ((typeof cur !== "undefined" && cur !== W) || !W.d.box.isConnected || H.isPhone()) return;
          const inDom = W.d.body && typeof W.d.body.contains === "function" ? W.d.body.contains(addr) : addr.isConnected;
          const live = inDom ? addr : (typeof W.d.body.querySelector === "function" ? W.d.body.querySelector('[data-nw-addr="1"]') : null);
          if (live && live.isConnected && typeof live.focus === "function") live.focus();
        }, 30);
      }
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
      const yes = U.btn(t("nw.fpYes"), "primary", () => answer(W, "fp", 1), { md: true });
      if (typeof yes.setAttribute === "function") yes.setAttribute("data-nw-fpyes", "1");
      if (W._focusKey !== "s1-fp") {
        W._focusKey = "s1-fp";
        setTimeout(() => {
          if ((typeof cur !== "undefined" && cur !== W) || !W.d.box.isConnected || H.isPhone()) return;
          const inDom = W.d.foot && typeof W.d.foot.contains === "function" ? W.d.foot.contains(yes) : yes.isConnected;
          const live = inDom ? yes : (typeof W.d.foot.querySelector === "function" ? W.d.foot.querySelector('[data-nw-fpyes="1"]') : null);
          if (live && live.isConnected && typeof live.focus === "function") live.focus();
        }, 30);
      }
      return [U.btn(t("c.cancel"), "tertiary", () => answer(W, "fp", 2), { md: true }), yes];
    }
    if (st.step === "password") {                                   // Н-3: ключ сверен, поле пароля
      body.push(U.kv([addrRow, keyRow]));
      let send = null;
      // stand 3.3.7.23 §5c: stream mode — the root password is never shown on screen: no «Показать», always dots
      // (the window masks the address the same way; turning the mode on closes the window — streamChanged)
      const sm = streamOn();
      if (sm) W.pwShow = false;
      // shown or not — in W (NODE-STILL): the next frame of the poll is the same and keeps the field with what is typed
      const pw = U.input({ type: W.pwShow ? "text" : "password", ac: "off", aria: t("nw.password"), onEnter: () => { if (send && !send.disabled) send.click(); } });
      if (typeof pw.setAttribute === "function") pw.setAttribute("data-nw-pw", "1");
      const eye = sm ? null : U.btn(t(W.pwShow ? "nw.hide" : "nw.show"), "ghost", () => {
        W.pwShow = pw.type === "password";
        pw.type = W.pwShow ? "text" : "password";
        eye.replaceChildren(document.createTextNode(t(W.pwShow ? "nw.hide" : "nw.show")));
      }, { md: true });
      body.push(U.field(t("nw.password"), pw, { btns: [eye] }));
      if (W.err) body.push(U.al("danger", W.err, ""));
      send = U.btn(t("nw.next"), "primary", () => {
        if (W.pwBusy) return;
        const v = pw.value;
        pw.value = "";
        pw.type = "password";
        W.pwShow = false;
        return password(W, v);
      }, { md: true });
      if (W.pwBusy) send.disabled = true;
      if (W._focusKey !== "s1-pw") {
        W._focusKey = "s1-pw";
        setTimeout(() => {
          if ((typeof cur !== "undefined" && cur !== W) || !W.d.box.isConnected || H.isPhone()) return;
          const inDom = W.d.body && typeof W.d.body.contains === "function" ? W.d.body.contains(pw) : pw.isConnected;
          const live = inDom ? pw : (typeof W.d.body.querySelector === "function" ? W.d.body.querySelector('[data-nw-pw="1"]') : null);
          if (live && live.isConnected && typeof live.focus === "function") live.focus();
        }, 30);
      }
      return [cancel, send];
    }
    if (st.step === "key") {                                        // вход ключом: строка для authorized_keys
      W._focusKey = "s1-key";
      body.push(U.kv([addrRow, keyRow]), U.p(t("nw.keyText")));
      if (st.line) body.push(U.code(st.line, { sec: "stm.w.key" }));
      return [cancel, U.btn(t("nw.keyDone"), "primary", () => answer(W, "key", 1), { md: true })];
    }
    if (st.step === "retake") {                                     // NODE-RETAKE: нода другого Kaskad — забрать с согласия
      W._focusKey = "s1-retake";
      const left = st.was === "left";                              // осталась от прежнего Kaskad (без его node.json)
      body.push(U.kv([addrRow, keyRow]), U.al("warning", t(left ? "nw.retakeLeftQ" : "nw.retakeQ"), t(left ? "nw.retakeLeftText" : "nw.retakeText"), { role: "alert" }));
      if (W.err) body.push(U.al("danger", W.err, ""));
      return [U.btn(t("c.cancel"), "tertiary", () => answer(W, "retake", 2), { md: true }), U.btn(t("nw.retakeYes"), "primary", () => answer(W, "retake", 1), { md: true })];
    }
    W._focusKey = "s1-busy";
    body.push(U.kv([addrRow, keyRow]));
    body.push(busyLine(st.step === "starting" || st.step === "scan" ? t("nw.scan") : lastLine(st)));
    return [cancel];
  }

  // ── шаг 2 «Что ставим» (Н-5…Н-7) ──
  function nExits(c, f) {
    const fams = famsOf(c, f);
    const eff = fams.filter((x) => x === 4 || (c.addr6 !== "none" && arr(f.v6).length));
    return c.products.length * eff.length;
  }
  // выходы по IPv6 будут: семейство выбрано (или по умолчанию — у ноды есть IPv6) и адрес IPv6 не «без него»
  const v6Planned = (c, f) => famsOf(c, f).indexOf(6) >= 0 && c.addr6 !== "none" && arr(f.v6).length > 0;
  function factsLine(f) {
    const mem = f.mem_mb ? f.mem_mb + " " + t("nw.mib") : "";
    return [f.os, mem, arr(f.v6).length ? t("nw.v6yes") : t("nw.v6no"), f.ufw && f.ufw.active ? t("nw.ufw") : ""].filter(Boolean).join(" · ");
  }
  const groupsOf = () => arr(H.groups());
  const famsOf = (c, f) => c.families || (arr(f.v6).length ? [4, 6] : [4]);
  function summary(c, f) {
    const fams = famsOf(c, f);
    const g = c.group ? (groupsOf().find((x) => x.v === c.group) || { l: c.group }).l : "";
    const prods = arr(c.products);
    const modes = [];
    if (prods.indexOf("goamnezia") >= 0) {
      modes.push(t(c.ga_mode === "pro" ? "nw.sumGaPro" : c.ga_mode === "lite_site" ? "nw.sumGaSite" : "nw.sumGaLite"));
    }
    if (prods.indexOf("govless") >= 0) {
      modes.push(t(c.gv_mode === "lite" ? "nw.sumGvLite" : "nw.sumGvPro"));
    }
    return [modes.join(" + "), fams.length === 2 ? t("nw.fam46") : "IPv" + fams[0], g ? t("nw.sumGroup", { g }) : t("nw.sumGroupDef"),
      c.shield.scan || c.shield.vk ? t("nw.sumShield") : t("nw.sumNoShield"),
      c.docker_user_lock ? t("nw.dockerLockSum") : "", c.ufw_enable ? t("nw.ufwSum") : ""].filter(Boolean).join(" · ");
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
    const pendRb = typeof f.pending_rollback === "string" && /^[0-9a-f]{16}$/.test(f.pending_rollback) ? f.pending_rollback : "";
    const partial = arr(f.partial_products).filter((x) => typeof x === "string");
    const busyMap = Object.assign({}, have);
    partial.forEach((id) => { if (!busyMap[id]) busyMap[id] = "partial"; });
    const freeProds = () => freeProducts(busyMap);
    if (c.take === null && present.length) {
      if (takeNo || pendRb) { c.take = false; c.products = pendRb ? [] : freeProds(); } else { c.take = true; c.products = present.slice(); }
    }
    if (c.take && (!present.length || takeNo || pendRb)) { c.take = false; c.products = pendRb ? [] : freeProds(); }
    if (!c.take && pendRb) c.products = [];
    else if (!c.take && c.products.some((id) => partial.indexOf(id) >= 0)) c.products = freeProds();
    // Н-7: отказ проверки — на месте строки фактов
    body.push(refused ? refusal(st, t("nw.noChange")) : U.p(t("nw.checked", { facts: factsLine(f) })));
    const pendMsg = pendRb ? (takeNo || ("E_ROLLBACK_PENDING (" + pendRb + "): goinstall --install-key rollback --iid " + pendRb)) : "";
    if (!refused && pendRb) body.push(U.al("danger", pendMsg, "", { code: "E_ROLLBACK_PENDING", role: "alert" }));
    if (!refused) {
      const cfMap = { whitevpn: "nw.cf.whitevpn", hostguard: "nw.cf.hostguard", whitevpn_hostguard: "nw.cf.whitevpn_hostguard",
        docker_user_drop: "nw.cf.docker_user_drop", ipv6_forwarding: "nw.cf.ipv6_forwarding" };
      const cfItems = [];
      if (Array.isArray(f.conflicts)) {
        f.conflicts.forEach((x) => {
          const code = isObj(x) ? String(x.code || "") : String(x || "");
          if (code === "ipv6_forwarding" && famsOf(c, f).indexOf(6) < 0) return;
          const line = (isObj(x) && typeof x.text === "string" && x.text) ? x.text : (cfMap[code] ? t(cfMap[code]) : "");
          if (line) cfItems.push(line);
        });
      } else if (isObj(f.conflicts)) {
        const cf = f.conflicts;
        if (cf.whitevpn === true && cf.hostguard === true) cfItems.push(t("nw.cf.whitevpn_hostguard"));
        else if (cf.whitevpn === true) cfItems.push(t("nw.cf.whitevpn"));
        else if (cf.hostguard === true) cfItems.push(t("nw.cf.hostguard"));
        if (cf.docker_user_drop === true) cfItems.push(t("nw.cf.docker_user_drop"));
        if (cf.ipv6_forwarding === false && arr(f.v6).length > 0 && famsOf(c, f).indexOf(6) >= 0) cfItems.push(t("nw.cf.ipv6_forwarding"));
      }
      if (cfItems.length) {
        const autoOn = c.auto_compat !== false;
        body.push(
          U.al(autoOn ? "success" : "warning", t("nw.autoCompatTitle"), autoOn ? t("nw.autoCompatDesc") : t("nw.autoCompatOff")),
          U.check([{ title: t("nw.autoCompatCheck"), desc: cfItems.join(" · "), on: autoOn,
            pick: (on) => { W.choice.auto_compat = typeof on === "boolean" ? on : !(W.choice.auto_compat !== false); draw(W); } }])
        );
      }
    }
    const ga = c.products.indexOf("goamnezia") >= 0, gv = c.products.indexOf("govless") >= 0;
    if (ga && gv) c.ga_mode = "lite";                 // оба — goAmnezia pro только «Лайт» (правило сервера, web.what_opts)
    const needDomain = !c.take && ((ga && c.ga_mode !== "lite") || (gv && c.gv_mode === "pro"));
    const canReality = gv && c.gv_mode === "pro" && !(ga && c.ga_mode !== "lite");
    let go = null, readyHint = null;
    const step2Live = () => {
      const s = W.st, fl = (s && s.facts) || {}, ch = W.choice;
      const ref = !!(s && FINAL.indexOf(s.step) >= 0);
      const rb = typeof fl.pending_rollback === "string" && /^[0-9a-f]{16}$/.test(fl.pending_rollback) ? fl.pending_rollback : "";
      const pt = arr(fl.partial_products).filter((x) => typeof x === "string");
      const hasGa = ch.products.indexOf("goamnezia") >= 0, hasGv = ch.products.indexOf("govless") >= 0;
      const nd = !ch.take && ((hasGa && ch.ga_mode !== "lite") || (hasGv && ch.gv_mode === "pro"));
      const cr = hasGv && ch.gv_mode === "pro" && !(hasGa && ch.ga_mode !== "lite");
      return { ch, ref, rb, pt, nd, cr };
    };
    const ok = () => {
      const q = step2Live();
      return !q.rb && q.ch.products.length && !q.ch.products.some((id) => q.pt.indexOf(id) >= 0) && (q.ch.take || q.ch.accept_terms) && (!q.nd || q.ch.domain);
    };
    const whyNot = () => {
      const q = step2Live();
      if (q.ref || q.rb || q.ch.take || !q.ch.products.length || q.ch.products.some((id) => q.pt.indexOf(id) >= 0)) return "";
      const missDom = q.nd && !q.ch.domain, missTerms = !q.ch.accept_terms;
      const showNoDom = !W.more && q.cr;
      if (missDom && missTerms) return t(showNoDom ? "nw.needDomTermsGv" : "nw.needDomTerms");
      if (missDom) return t(showNoDom ? "nw.needDomGv" : "nw.needDom");
      if (missTerms) return t("nw.needTerms");
      return "";
    };
    const sync = () => {
      if (go) go.disabled = !ok() || !!W.whatBusy;
      if (readyHint) {
        const msg = whyNot();
        readyHint.textContent = msg;
        readyHint._liveTo = msg;
        readyHint.hidden = !msg;
      }
    };
    const submit = () => { if (ok() && !W.whatBusy) what(W); };
    // Н-103 (круг 14): goAmnezia pro отдаёт по выходу на каждый включённый профиль (3.1 и 2.0 — четыре на два адреса), а
    // сколько профилей включено, нода скажет, только выдав выходы, — число не обещаем: «по выходу на профиль и адрес»
    const takeN = (prods) => (prods.indexOf("goamnezia") >= 0 ? t("nw.nOutProf") : H.tn("nw.nOut", nExits(Object.assign({}, c, { products: prods }), f)));
    if (!W.more || refused || c.take) {
      const take = present.length ? { title: t("nw.take"), desc: refused || takeNo || pendRb ? "" : takeN(present),
        note: pendRb ? "" : (takeNo || t("nw.takeNote", { v: present.map((id) => TITLE[id] + " " + have[id]).join(", ") })),
        on: !!c.take, dis: refused || !!takeNo || !!pendRb,
        pick: () => {
          const haveNow = (W.st && W.st.facts && W.st.facts.products) || {};
          W.choice.take = true;
          W.choice.products = Object.keys(TITLE).filter((id) => haveNow[id]);
          W.more = false;
          draw(W);
        } } : null;
      body.push(lab(t("nw.what")), U.radio(PICKS.map((p) => {
        const part = p.p.filter((id) => partial.indexOf(id) >= 0);
        const busy = p.p.filter((id) => have[id] && part.indexOf(id) < 0);
        const note = part.length ? t("nw.partial") : (busy.length ? t("nw.present", { v: busy.map((id) => TITLE[id] + " " + have[id]).join(", ") }) : "");
        return { title: pickName(p), desc: refused ? "" : H.tn("nw.nOut", nExits(Object.assign({}, c, { products: p.p }), f)),
          note,
          on: !c.take && c.products.length > 0 && pickOf(c) === p, dis: refused || !!pendRb || part.length > 0 || busy.length > 0,
          pick: () => { W.choice.take = false; W.choice.products = p.p.slice(); if (p.id === "both") W.choice.ga_mode = "lite"; draw(W); } };
      }).concat(take ? [take] : []), { aria: t("nw.what") }));
      if (!refused && pendRb) { /* banner above already explains the pending rollback */ }
      else if (!refused && c.take) body.push(U.p(t("nw.takeText")));
      else if (!refused) {
        const tuneBtn = U.btn(t("nw.tune"), "link", () => { W.more = true; draw(W); });
        tuneBtn.setAttribute("aria-expanded", "false");
        body.push(el("div", { class: "nw-sumrow" }, el("span", { class: "gx-p", text: summary(c, f) }), tuneBtn));
        if (needDomain) body.push(domainField(c, sync, f, submit));
        // goVLESS по умолчанию работает через TLS своим доменом (владелец 20.10) и теперь выбран сразу — домена у ноды
        // нет: Reality одним нажатием здесь же, а не выключенная «Поставить» с выбором под «Настроить»; обратно — тоже
        if (canReality) body.push(el("div", { class: "nw-nodomain" }, U.btn(t("nw.noDomain"), "tertiary", () => { W.choice.gv_mode = "lite"; draw(W); })));
        else if (gv && c.gv_mode === "lite") body.push(el("div", { class: "nw-sumrow" }, el("span", { class: "gx-p", text: t("nw.gvLiteNow") }),
          U.btn(t("nw.haveDomain"), "link", () => { W.choice.gv_mode = "pro"; draw(W); })));
      }
    } else {                                                         // Н-6: «Настроить» раскрыто
      const hide = U.btn(t("nw.tuneHide"), "link", () => { W.more = false; draw(W); });
      hide.setAttribute("aria-expanded", "true");
      body.push(U.kv([{ k: t("nw.what"), v: pickName(pickOf(c)) + " · " + H.tn("nw.nOut", nExits(c, f)), btns: [U.btn(t("nw.change"), "link", () => { W.more = false; draw(W); })] }]),
        el("div", {}, hide));
      tune(W, body, f, ga, gv, sync, needDomain, submit);
    }
    // владелец 14.11: у сервера Kaskad нет IPv6 (facts.kaskad_v6 — сервер спросил своё ядро о маршруте и адресе) — выходы
    // ноды по IPv6 не заработают, устройства молча пойдут по IPv4: сказать до «Поставить» / «Взять», с «Только IPv4»
    if (!refused && !pendRb && f.kaskad_v6 === false && v6Planned(c, f)) body.push(U.al("warning", t("nw.k6T"), t("nw.k6B"), {
      btns: arr(f.v4).length ? [U.btn(t("nw.k6Only4"), "tertiary", () => { W.choice.families = [4]; draw(W); })] : [] }));
    if (!refused && !pendRb && !c.take) {
      // предупреждения ufw — те же, что говорит flow.add в CLI (gw_nodes.ui.ufw_*), но до «Поставить», а не после
      if (f.ufw && f.ufw.limit22) body.push(U.al("warning", t("nw.ufwLimit22"), ""));
      if (f.ufw && f.ufw.active && needDomain && c.auto_compat === false) body.push(U.al("warning", t("nw.ufwDomain"), ""));
      body.push(U.check([{ title: t("nw.terms", { names: c.products.map((id) => TITLE[id]).join(t("nw.and")) }), on: c.accept_terms,
        pick: (on) => { W.choice.accept_terms = typeof on === "boolean" ? on : !W.choice.accept_terms; draw(W); } }]));
      const initWhy = whyNot();
      readyHint = el("div", { class: "nw-ready-hint", role: "status", "aria-live": "polite", hidden: !initWhy, text: initWhy });
      readyHint._live = true;
      body.push(readyHint);
    }
    if (W.err) body.push(U.al("danger", W.err, ""));
    const back = U.btn(t("nw.back"), "tertiary", () => change(W), { md: true });
    if (refused) return [back, U.btn(t("nw.again"), "primary", () => again(W), { md: true })];
    const goText = c.take && c.products.indexOf("goamnezia") >= 0 ? t("nw.takeGoAll") : H.tn(c.take ? "nw.takeGo" : "nw.go", nExits(c, f));
    go = U.btn(goText, "primary", () => what(W), { md: true });      // не dis: у U.btn с dis нет обработчика
    sync();
    return [back, go];
  }
  function domainField(c, sync, f, onSubmit) {
    const hint = f && !v6Planned(c, f) ? t("nw.domainHintV4") : t("nw.domainHint");
    return U.field(t("nw.domain"), U.input({ value: c.domain, mono: true, ph: "vpn.example.com", aria: t("nw.domain"),
      onInput: (v, inp) => { c.domain = v.trim(); if (inp) inp._kv = c.domain; sync(); },
      onEnter: () => { if (typeof onSubmit === "function") onSubmit(); } }), { hint });
  }
  function tune(W, body, f, ga, gv, sync, needDomain, submit) {
    const c = W.choice, re = () => draw(W);
    if (ga && !gv) body.push(U.field(t("nw.gaMode"), U.select(["lite", "lite_site", "pro"].map((m) => ({ v: m, l: t(GA_MODE[m]) })), c.ga_mode, (v) => { W.choice.ga_mode = v; re(); })));
    if (gv) body.push(U.field(t("nw.gvMode"), U.select(["pro", "lite"].map((m) => ({ v: m, l: t(GV_MODE[m]) })), c.gv_mode, (v) => { W.choice.gv_mode = v; re(); })));
    if (needDomain) body.push(domainField(c, sync, f, submit));
    const v6 = arr(f.v6).length > 0, fams = famsOf(c, f);
    body.push(U.seg([[[4], "IPv4"], [[6], "IPv6"], [[4, 6], t("nw.fam46")]].map((x) => ({ label: x[1], dis: x[0].indexOf(6) >= 0 && !v6,
      on: JSON.stringify(fams) === JSON.stringify(x[0]), pick: () => { W.choice.families = x[0]; re(); } })), { label: t("nw.families") }));
    body.push(U.field(t("nw.group"), U.select([{ v: "", l: t("nw.groupDefault") }].concat(groupsOf()), c.group, (v) => { W.choice.group = v; })));
    const shItems = [{ title: t("nw.shScan"), on: c.shield.scan, pick: (on) => { W.choice.shield.scan = typeof on === "boolean" ? on : !W.choice.shield.scan; re(); } },
      { title: t("nw.vk"), on: c.shield.vk, pick: (on) => { W.choice.shield.vk = typeof on === "boolean" ? on : !W.choice.shield.vk; re(); } },
      { title: t("nw.ufwEnable"), on: !!c.ufw_enable, pick: (on) => { W.choice.ufw_enable = typeof on === "boolean" ? on : !W.choice.ufw_enable; re(); } }];
    if (ga) shItems.push({ title: t("nw.dockerLock"), desc: t("nw.dockerLockDesc"), on: !!c.docker_user_lock, pick: (on) => { W.choice.docker_user_lock = typeof on === "boolean" ? on : !W.choice.docker_user_lock; re(); } });
    body.push(lab(t("nw.shield")), U.check(shItems));
    if (gv) {
      body.push(U.field(t("nw.gvPanel"), U.input({ value: c.gv_panel_port, num: true, im: "numeric", ph: t("nw.auto"), onInput: (v, inp) => { W.choice.gv_panel_port = v.trim(); if (inp) inp._kv = W.choice.gv_panel_port; } })));
      body.push(U.field(t("nw.gvSub"), U.input({ value: c.gv_sub_port, num: true, im: "numeric", ph: t("nw.auto"), onInput: (v, inp) => { W.choice.gv_sub_port = v.trim(); if (inp) inp._kv = W.choice.gv_sub_port; } })));
    }
    if (ga) {
      body.push(U.field(t("nw.gaPort"), U.input({ value: c.ga_port, num: true, im: "numeric", ph: "443", onInput: (v, inp) => { W.choice.ga_port = v.trim(); if (inp) inp._kv = W.choice.ga_port; } })));
      body.push(U.field(t("nw.gaDns"), U.input({ value: c.ga_dns, mono: true, ph: "1.1.1.1, 1.0.0.1", onInput: (v, inp) => { W.choice.ga_dns = v.trim(); if (inp) inp._kv = W.choice.ga_dns; } })));
    }
    if (arr(f.v4).length > 1) body.push(U.field(t("nw.addr4"), U.select([{ v: "", l: t("nw.auto") }].concat(arr(f.v4).map((a) => ({ v: a, l: a }))), c.addr4, (v) => { W.choice.addr4 = v; })));
    if (v6) body.push(U.field(t("nw.addr6"), U.select([{ v: "", l: t("nw.auto") }, { v: "none", l: t("nw.addr6none") }].concat(arr(f.v6).map((a) => ({ v: a, l: a }))), c.addr6, (v) => { W.choice.addr6 = v; re(); })));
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
      return { id: e.id || "", name: String((r && r.name) || e.where || e.name || ""), up: s === "up", st: s,
        family: e.family === 4 || e.family === 6 ? e.family : null };
    });
  }
  // ещё ждём проверок: есть выход с id, который проверяется или ещё не в списке, и не прошло NODE_SETTLE_MS после
  // «Готово». Выход без id (пул отказал: такой ключ там уже есть) проверки не ждёт — итог «Готово: работают a из n»
  const settled = (W) => !!W.doneAt && Date.now() - W.doneAt > NODE_SETTLE_MS;
  const stillChecking = (W, xs) => !settled(W) && xs.some((x) => x.id && (x.st === "check" || x.st === "wait"));
  function step3(W, body) {
    const st = W.st, n = W.node;
    const preBad = !!(st && ["refused", "failed", "lost"].indexOf(st.step) >= 0);
    if (W.byNode && !n && !preBad) {
      body.push(typeof U.skel === "function" ? U.skel(2) : busyLine(t("nw.working")));
      if (W.err) body.push(U.al("danger", W.err, ""));
      return [U.btn(t("nw.closeWin"), "tertiary", () => W.d.close(), { md: true })];
    }
    const r = ringOf(W);
    const finished = !!(n && ["access", "ack", "done"].indexOf(n.step) >= 0);
    const done = !!(finished && !r.error);
    const bad = r.error || preBad;
    const xs = exitsOf(n), up = xs.filter((x) => x.up).length, checking = stillChecking(W, xs);
    const upXs = xs.filter((x) => x.up), downXs = xs.filter((x) => x.st === "down");
    // Н-103: «Взять выходы» goAmnezia pro — по выходу на каждый включённый профиль: сколько, нода скажет, когда их выдаст.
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
    body.push(lab(bad && !take ? t("nw.stopped") : head));
    body.push(ringEl(r, done));
    if (bad) {
      const retry = n && n.restart ? U.btn(t("nd.restart"), "tertiary", () => {
        const curNode = W.node;
        if (curNode && Number.isInteger(curNode.port) && curNode.port > 0 && curNode.port <= 65535) {
          W.port = String(curNode.port);
          W.other = curNode.port !== 22;
        }
        return again(W);
      }) : n && !n.running && N.retry ? (() => {
        const b = U.btn(t("nw.retry"), "tertiary", () => retryDoneNode(W));
        if (W.retrying) { b.disabled = true; b.setAttribute("aria-busy", "true"); }
        return b;
      })() : null;
      const copy = n && n.support ? U.copyBtn(n.support, t("nw.copySupport"), { kind: "tertiary" }) : null;
      if (copy) copy._still = String(n.support);
      const message = n && n.diagnostic ? n.text.replace(/^[^:]+: /, "") : n && n.text;
      const code = n && n.diagnostic && n.iid ? n.diagnostic + " · iid=" + n.iid : n && (n.diagnostic || n.code);
      body.push(message ? U.al("danger", message, "", { code, role: "alert", btns: [retry, copy] }) : refusal(st || {}));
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
    } else if (!checking && !(W.k6no && downXs.length > 0 && downXs.every((x) => x.family === 6)) && ((upXs.length > 0 && downXs.length > 0) || (!upXs.length && !downXs.length && n && n.code === "E_LEGS_SOME"))) {
      const v4DownV6Up = upXs.length > 0 && downXs.length > 0 && downXs.every((x) => x.family === 4) && upXs.some((x) => x.family === 6);
      const retryBtn = N && typeof N.retry === "function" ? U.btn(t("nw.retry"), "tertiary", () => retryDoneNode(W), { md: true }) : null;
      if (retryBtn && W.retrying) { retryBtn.disabled = true; retryBtn.setAttribute("aria-busy", "true"); }
      body.push(U.al("warning", t("nw.someDownT", { down: downXs.length || Math.max(1, xs.length - upXs.length), n: xs.length }),
        t(v4DownV6Up ? "nw.someDownV4" : "nw.someDownB"), { btns: [retryBtn] }));
    }
    const CHIP = { up: ["nw.xUp", "success"], down: ["nw.xDown", "danger"], check: ["nw.xCheck", "default"], wait: ["nw.xWait", "default"] };
    if (xs.length) body.push(U.list(xs.map((x) => ({ title: x.name, chips: [U.chip(t(CHIP[x.st][0]), CHIP[x.st][1])] }))));
    // «Готово»: продуктом на ноде управляют на самой ноде (учёток для человека Kaskad не создаёт; владелец 12.11)
    const cmds = finished ? arr(n.products).map((p) => CMD[typeof p === "string" ? p : p && p.id]).filter(Boolean) : [];
    if (cmds.length) body.push(U.p(t("nw.manage", { cmds: cmds.join(" / ") })));
    // у сервера Kaskad нет IPv6, а у этой ноды есть выходы по IPv6: «не отвечает» у них — от этого (список нод говорит)
    if (W.k6no && arr(n && n.exits).some((e) => isObj(e) && e.family === 6)) body.push(U.al("warning", t("nw.k6T"), t("nw.k6After")));
    if (W.err) body.push(U.al("danger", W.err, ""));
    if (!done && !bad) body.push(U.p(t(take ? "nw.canCloseTake" : "nw.canClose")));
    if (finished && n.access === "pending" && !W.access && !W.xui && !N.access) body.push(U.p(t("nw.accessPanel")));     // мастер: доступ — в панели
    else if (finished && n.access === "pending" && !W.access && !W.xui) {
      const accBtn = U.btn(t("nd.access"), "tertiary", () => showAccess(W), { md: true });
      if (W.accessBusy) { accBtn.disabled = true; if (typeof accBtn.setAttribute === "function") accBtn.setAttribute("aria-busy", "true"); }
      body.push(el("div", { class: "nw-sumrow" }, el("span", { class: "gx-p", text: t("nw.accessOnce") }), accBtn));
    }
    if (finished && n && n.has_xui_access && !W.xui && n.access !== "pending" && N && N.access) {
      const revBtn = U.btn(t("nw.xuiReveal"), "tertiary", () => showAccess(W), { md: true });
      if (W.accessBusy) { revBtn.disabled = true; if (typeof revBtn.setAttribute === "function") revBtn.setAttribute("aria-busy", "true"); }
      body.push(lab(t("nw.xuiTitle")),
        el("div", { class: "nw-sumrow" }, el("span", { class: "gx-p", text: t("nw.xuiMaskedDesc") }), revBtn));
    }
    if (W.xui && isObj(W.xui)) {
      const sm = typeof streamOn === "function" && streamOn();
      if (sm) W.xuiPwShow = false;
      const xui = W.xui, showPw = W.xuiPwShow && !sm;
      const pwBtns = sm ? [] : [U.btn(t(showPw ? "nw.hide" : "nw.show"), "ghost", () => { W.xuiPwShow = !W.xuiPwShow; draw(W); })];
      const rows = [
        { k: t("nw.xuiUrl"), v: String(xui.url || ""), mono: true, wrap: true, copy: String(xui.url || ""), sec: "stm.w.pass" },
        { k: t("nw.xuiUser"), v: String(xui.username || ""), mono: true, copy: String(xui.username || ""), sec: "stm.w.pass" },
        { k: t("nw.xuiPass"), v: showPw ? String(xui.password || "") : "••••••••••••", mono: true, copy: String(xui.password || ""), sec: showPw ? "stm.w.pass" : undefined, btns: pwBtns },
      ];
      if (xui.panel_port) rows.push({ k: t("nw.xuiPort"), v: String(xui.panel_port), mono: true });
      if (xui.web_base_path) rows.push({ k: t("nw.xuiPath"), v: String(xui.web_base_path), mono: true, sec: "stm.w.pass" });
      const xuiKv = U.kv(rows);
      if (xuiKv) xuiKv._still = JSON.stringify([xui.url || "", xui.username || "", xui.password || "", xui.panel_port || "", xui.web_base_path || ""]);
      body.push(el("div", { class: "nw-sumrow" }, lab(t("nw.xuiTitle")),
        U.btn(t("nw.xuiHide"), "ghost", () => { W.xui = null; W.xuiPwShow = false; draw(W); })), xuiKv);
    }
    if (W.access && W.access.length) body.push(U.p(t("nd.accessOnce")), ...W.access.map((x) => U.code(String(x), { sec: "stm.w.pass" })));
    if (finished && n && n.managed && N && typeof N.label === "function" && arr(n.products).some((p) => (typeof p === "string" ? p : p && p.id) === "goamnezia")) {
      const locked = n.docker_user_lock === true;
      const togBtn = U.btn(t(locked ? "nw.dockerLockDisable" : "nw.dockerLockEnable"), locked ? "tertiary" : "secondary", () => toggleDockerLock(W), { md: true });
      if (W.lockBusy) togBtn.disabled = true;
      body.push(lab(t("nw.dockerLockTitle")),
        el("div", { class: "nw-sumrow" }, U.chip(t(locked ? "nw.dockerLockOn" : "nw.dockerLockOff"), locked ? "success" : "default"), togBtn),
        W.lockBusy ? busyLine(t("nw.dockerLockBusy")) : U.p(t("nw.dockerLockWarn")));
    }
    const foot = [];
    if (st && FINAL.indexOf(st.step) < 0 && st.phase === "check") foot.push(U.btn(t("c.cancel"), "tertiary", () => cancel(W), { md: true }));
    // nit 2 (REV NODE-HDR): окно из метки шапки на ноду, которой больше нет, — только «Закрыть» («Назад» открывал пустое окно добавления)
    if (W.byNode && !n && bad) { foot.push(U.btn(t("c.close"), "primary", () => W.d.close(), { md: true })); return foot; }
    if (bad && !n) foot.push(U.btn(t("nw.back"), "tertiary", () => change(W), { md: true }));
    foot.push(done || bad ? U.btn(t("nw.finish"), "primary", () => W.d.close(), { md: true }) : U.btn(t("nw.closeWin"), "tertiary", () => W.d.close(), { md: true }));
    return foot;
  }

  // ── сервер ──
  const bad = (W, e) => { W.err = (e && e.message) || t("nw.failed"); W._focusKey = ""; draw(W); };
  const takeState = (W, st) => {
    if (!st) return;
    if (W.st && Number(W.st.updated) > 0 && Number(st.updated) > 0 && Number(st.updated) < Number(W.st.updated)) return;
    W.st = st;
  };
  async function start(W) {
    if (W.starting || W.browser) return;
    const liveAddr = W.d && W.d.body && typeof W.d.body.querySelector === "function" ? W.d.body.querySelector('[data-nw-addr="1"]') : null;
    if (W.host) {
      applySshTarget(W, W.host, liveAddr, false);
      if (!W.host) { W.err = ""; W._focusKey = ""; draw(W); return; }
    }
    const mine = W.seq;
    W.starting = true;
    W.err = "";
    W.pwShow = false;                                // a new session: the root password field starts hidden
    let r;
    try {
      r = await N.add({ host: W.host, port: Number(W.port) || 22, auth: W.auth });
    } catch (e) {
      W.starting = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      if (e && e.code === "busy") { W.busyHost = String((e.data && e.data.host) || "?"); W._focusKey = ""; draw(W); return; }
      bad(W, e);
      return;
    }
    W.starting = false;
    if (W.seq !== mine || cur !== W || !W.d.box.isConnected) {
      if (r && r.sid) N.cancel({ sid: r.sid }, false).catch(() => {});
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
    if (W.changing) return;
    const mine = W.seq;
    W.changing = true;
    try {
      if (W.sid && W.st && FINAL.indexOf(W.st.step) < 0) { try { await N.cancel({ sid: W.sid }); } catch (e) { /* сессия уже закрыта */ } }
    } finally { W.changing = false; }
    if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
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
    const mine = W.seq;
    try {
      await N.cancel({ other: true });
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      W.busyHost = "";
      draw(W);
    } catch (e) {
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
    }
  }
  async function poll(W) {
    const mine = W.seq;
    while (W.seq === mine && W.d.box.isConnected && W.sid && W.st && FINAL.indexOf(W.st.step) < 0) {
      try {
        const r = await N.state({ sid: W.sid, since: W.st.updated || 0 });
        if (W.seq !== mine || !W.d.box.isConnected) return;
        if (r && r.state) {
          takeState(W, r.state);
          draw(W);
        }
      } catch (e) {
        if (W.seq !== mine || !W.d.box.isConnected) return;
        if (e && e.code === "sid") { W.st = Object.assign({}, W.st, { step: "lost", text: e.message }); draw(W); return; }
        await new Promise((res) => setTimeout(res, 1500));
      }
    }
    if (W.seq === mine && W.d.box.isConnected && W.st && W.st.step === "started") pollNode(W);
  }
  async function pollNode(W) {
    const mine = W.seq, myPoll = (W._pollSeq = (W._pollSeq || 0) + 1);
    while (W.seq === mine && W._pollSeq === myPoll && W.d.box.isConnected) {
      let delay = 2000;
      try {
        const lockVer = W._lockVer || 0;
        const d = await N.list();
        if (W.seq !== mine || W._pollSeq !== myPoll || !W.d.box.isConnected) return;
        const targetId = W.nodeId || (W.st && W.st.node);
        const n = arr(d.nodes).find((x) => x.id === targetId);
        W.k6no = d.kaskad_v6 === false;
        // NODE-HDR: окно из шапки на ноду, которой больше нет (удалили в другой вкладке) — так и сказать, без вечного опроса
        if (!n && W.byNode) { W.st = { step: "lost", node: targetId, text: t("nw.nodeGone") }; W.node = null; draw(W); return; }
        if (n && !W.host && typeof n.host === "string") W.host = n.host;
        if (n) {
          const keepLock = (W.lockBusy || (W._lockVer || 0) !== lockVer) && W.node && W.node.id === n.id;
          W.node = { id: n.id, state: String(n.state || ""), step: String(n.step || ""), access: String(n.access || ""), code: n.code || "", text: String(n.text || ""), exits: arr(n.exits), products: arr(n.products),
            restart: n.restart === true, running: n.running === true, port: Number(n.port), diagnostic: String(n.diagnostic || ""), support: String(n.support || ""),
            iid: /^[a-f0-9]{16}$/.test(n.iid) ? n.iid : "",
            plan: Math.max(0, Math.min(99, Math.floor(Number(n.plan) || 0))),
            has_xui_access: n.has_xui_access === true, xui_panel_port: Number(n.xui_panel_port) || null,
            docker_user_lock: keepLock ? W.node.docker_user_lock : n.docker_user_lock === true,
            docker_user_ports: keepLock ? W.node.docker_user_ports : arr(n.docker_user_ports), managed: n.managed === true,
            ring: isObj(n.ring) ? { stage: Number(n.ring.stage) || 1, part: Number(n.ring.stage_part) || 0, error: n.ring.error === true, fact: String(n.ring.fact || ""), since: Number(n.ring.since) || null } : null };
          if (n.running && ["access", "ack", "done"].indexOf(n.step) < 0) delay = 1200;
        }
        draw(W);
        // выходы ноды появились — их состояние из ресурса exits панели (строки «работает / не отвечает»)
        if (n && arr(n.exits).length) {
          await Promise.resolve(H.loadExits()).catch(() => {});
          if (W.seq !== mine || W._pollSeq !== myPoll || !W.d.box.isConnected) return;
          draw(W);
        }
        if (n && n.ring && n.ring.error && !n.running) return;
        if (n && ["access", "ack", "done"].indexOf(n.step) >= 0) {
          // Н-101: установка кончилась, а выход ещё проверяется — опрос дальше (не дольше 3 мин), итог окна пересчитается сам
          W.doneAt = W.doneAt || Date.now();
          const xs = exitsOf(W.node);
          const staleAfterRetry = W.node.state === "ready" && (
            (!W.node.code && xs.some((x) => x.id && !x.up)) ||
            (W.node.code === "E_LEGS_SOME" && !xs.some((x) => x.up))
          );
          if (!staleAfterRetry) W.retrySettleUntil = 0;
          if (!stillChecking(W, xs) && !(staleAfterRetry && Date.now() < (W.retrySettleUntil || 0))) {
            draw(W);
            return;
          }          // итог — с последним состоянием
        }
      } catch (e) { /* сеть: следующий круг */ }
      await new Promise((res) => setTimeout(res, delay));
    }
  }
  async function answer(W, step, value) {
    if (W.ansBusy) return;
    const mine = W.seq;
    W.ansBusy = true;
    W.err = "";
    try {
      const r = await N.answer({ sid: W.sid, step, value });
      W.ansBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      takeState(W, r && r.state);
    } catch (e) {
      W.ansBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
      return;
    }
    draw(W);
  }
  async function password(W, pw) {
    if (W.pwBusy) return;
    W.err = "";
    if (!pw) { W.err = t("nw.passwordEmpty"); W._focusKey = ""; draw(W); return; }
    const mine = W.seq;
    W.pwBusy = true;
    draw(W);
    try {
      const r = await N.password(W.sid + "\n" + pw);
      W.pwBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      takeState(W, r && r.state);
    } catch (e) {
      W.pwBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
      return;
    }
    draw(W);
  }
  function whatValue(c) {
    const port = (v) => (v === "" ? null : Number(v));
    if (c.take) {
      const tk = { take: true, families: c.families, group: c.group || null, addr4: c.addr4 || null, addr6: c.addr6 || null };
      if (c.auto_compat === false) tk.auto_compat = false;
      if (c.ufw_enable === true) tk.ufw_enable = true;
      return tk;
    }
    const out = { products: c.products.slice(), ga_mode: c.products.indexOf("goamnezia") >= 0 ? c.ga_mode : null, gv_mode: c.products.indexOf("govless") >= 0 ? c.gv_mode : null,
      domain: c.domain || null, families: c.families, group: c.group || null, shield: Object.assign({}, c.shield), gv_panel_port: port(c.gv_panel_port),
      gv_sub_port: port(c.gv_sub_port), ga_port: port(c.ga_port), ga_dns: c.ga_dns ? c.ga_dns.split(",").map((x) => x.trim()).filter(Boolean) : null,
      addr4: c.addr4 || null, addr6: c.addr6 || null, accept_terms: c.accept_terms === true };
    if (c.docker_user_lock === true) out.docker_user_lock = true;
    if (c.ufw_enable === true) out.ufw_enable = true;
    if (c.auto_compat === false) out.auto_compat = false;
    return out;
  }
  async function what(W) {
    if (W.whatBusy) return;
    const mine = W.seq;
    W.whatBusy = true;
    W.err = "";
    try {
      const r = await N.answer({ sid: W.sid, step: "what", value: whatValue(W.choice) });
      W.whatBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      W.went = true;                                 // «Поставить N выходов» — закрыть окно больше не отмена
      takeState(W, r && r.state);
    } catch (e) {
      W.whatBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
      return;
    }
    draw(W);
  }
  async function cancel(W) {
    const mine = W.seq;
    try {
      const r = await N.cancel({ sid: W.sid });
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      if (r && r.state) takeState(W, r.state);
    } catch (e) {
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
      return;
    }
    draw(W);
  }
  async function showAccess(W) {
    if (W.accessBusy || !W.node) return;
    const mine = W.seq, nodeId = W.node.id;
    W.accessBusy = true;
    W.err = "";
    draw(W);
    try {
      const r = await N.access(nodeId);
      W.accessBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected || !W.node || W.node.id !== nodeId) return;
      W.xui = isObj(r.xui) ? r.xui : null;
      W.xuiPwShow = false;
      const lines = r.shown ? arr(r.lines) : [];
      W.access = W.xui ? lines.filter((x) => !W.xui.password || String(x).indexOf(W.xui.password) < 0) : lines;
      if (!r.shown && !W.xui) W.err = t(r.lost ? "nd.accessLost" : "nd.accessGone");
    } catch (e) {
      W.accessBusy = false;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
      return;
    }
    draw(W);
  }
  async function retryDoneNode(W) {
    if (W.retrying || !W.node || !N || typeof N.retry !== "function") return;
    const mine = W.seq, myPoll = (W._pollSeq = (W._pollSeq || 0) + 1), nodeId = W.node.id;
    W.retrying = true;
    W.err = "";
    draw(W);
    try {
      await N.retry(nodeId);
      if (W.seq !== mine || W._pollSeq !== myPoll || cur !== W || (W.d && W.d.box && !W.d.box.isConnected)) { W.retrying = false; return; }
      await Promise.resolve(H.loadExits()).catch(() => {});
      W.retrying = false;
      if (W.seq !== mine || W._pollSeq !== myPoll || cur !== W || (W.d && W.d.box && !W.d.box.isConnected)) return;
      W.doneAt = 0;
      W.retrySettleUntil = Date.now() + 20000;
      draw(W);
      pollNode(W);
    } catch (e) {
      W.retrying = false;
      if (W.seq !== mine || W._pollSeq !== myPoll || cur !== W || (W.d && W.d.box && !W.d.box.isConnected)) return;
      bad(W, e);
    }
  }
  async function toggleDockerLock(W) {
    if (!W.node || W.lockBusy || !N || typeof N.label !== "function") return;
    const mine = W.seq, nodeId = W.node.id, wantLock = !(W.node.docker_user_lock === true);
    W._lockVer = (W._lockVer || 0) + 1;
    W.lockBusy = true;
    W.err = "";
    draw(W);
    try {
      const r = await N.label(nodeId, { docker_user_lock: wantLock });
      W.lockBusy = false;
      W._lockVer = (W._lockVer || 0) + 1;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected || !W.node || W.node.id !== nodeId) return;
      if (r && isObj(r.node)) {
        W.node.docker_user_lock = r.node.docker_user_lock === true;
        W.node.docker_user_ports = arr(r.node.docker_user_ports);
      } else {
        W.node.docker_user_lock = wantLock;
      }
      if (H && typeof H.onClosed === "function") H.onClosed();
    } catch (e) {
      W.lockBusy = false;
      W._lockVer = (W._lockVer || 0) + 1;
      if (W.seq !== mine || cur !== W || !W.d.box.isConnected) return;
      bad(W, e);
      return;
    }
    draw(W);
  }

  // хозяин — панель: компоненты, окна, API и ресурсы ядра (K)
  const panelHost = (K) => ({ el: K.el, t: K.t, tn: K.tn, U: K.U, icon: K.icon, isPhone: K.isPhone, fmtDur: K.fmtDur, openDialog: K.openDialog,
    confirm: K.confirmDialog, openSsh: (addr) => K.openNodeAdd({ existing: true, sshHost: addr }),
    ipTerms: K.ndIpTerms, ipReport: K.ndIpReport,
    billing: K.openPartnerBilling, providers: K.API.exitProviders, viewer: K.openPartnerViewer, login: K.openPartnerLogin, connectAeza: K.connectAeza,
    api: K.API.nodes, exits: () => (K.R.exits && K.R.exits.loaded && K.R.exits.data ? K.R.exits.data.rows : []), loadExits: () => K.load("exits"),
    groups: () => {
      const pol = K.R.policy && K.R.policy.data && !K.R.policy.missing ? arr(K.R.policy.data.policy && K.R.policy.data.policy.groups) : [];
      return pol.filter((g) => g.role !== "ru").map((g) => ({ v: g.id, l: String(g.name || g.label || g.id) }));
    },
    pilotViewed: K.pilotViewed, onClosed: () => K.load("nodes"), onRefused: () => { if (K.ndWinSeen) K.ndWinSeen(); },
    delNode: K.ndDelId ? (id, o) => K.ndDelId(id, o) : null });
  window.KaskadNodeAdd = { open, close: () => { if (cur) cur.d.close(); }, isOpen: () => !!cur, refusedHost };
  const K = window.KaskadPanel;
  if (!K) return;
  // build — как у других частей (K.part требует его): кнопка, открывающая окно; блок «Ноды выхода» зовёт open сам
  K.part("nodes", { build: (box) => box.replaceChildren(K.U.btn(K.t("nd.add"), "tertiary", () => open(panelHost(K), {}), { md: true })),
    open: (o) => open(panelHost(K), o),
    openNode: (id, host) => open(panelHost(K), { node: id, host: host || "" }) });
})();
