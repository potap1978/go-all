/* Kaskad 3 — «Выходы → Группы» и деталь выхода (этап 1, T8; SE §7.1–7.3, §7.9; SPEC-groups §8). Часть раздела
   «Выходы»: её грузит app.js (K.loadPart("exits-groups")) при первом входе на вкладку «Группы» или в деталь выхода —
   pages/exits-groups-i18n-ru.js (+ -en.js при английском), затем этот файл; он регистрирует часть через K.part().

   Данные — ресурсы ядра R.policy (GET /api/gw/policy) и R.exits (GET /api/gw/exits); записи — K.API (контракт §7.9).
   Правила записей (SE §7 «Версия политики»): форма группы копит правки до «Сохранить» (Kit.saveBar, base_rev, один
   PUT /api/gw/policy с изменённой группой от сохранённой политики); кнопки над одним объектом — сразу, своим запросом,
   подтверждение на месте со своим ?dry=1 (Kit.confirmAction); пока у группы несохранённые правки, кнопки «сразу» над
   ней, её выходами и над ней как целью выключены. После каждой своей записи — перечитать политику и выходы; открытые
   формы перекладываются (Kit.rebaseModel): объект не менялся — молча, менялся — список «Применить снова».
   Вид (UI-A2, HANDOFF r3 «Выходы › Группы»): группы и «Тест скорости» — свёрнутыми строками (имя, уровни, выходы,
   устройства, состояние), раскрытие по нажатию на всю ширину; «Поведение» и «Проверки» — вторым раскрытием в группе;
   что раскрыто, помнят переменные части (живая перерисовка не схлопывает). Одна акцентная кнопка на экран (accentOf).
   Классы — компонентов (gx-*, ga-btn) и свои kk-eg-* (styles.css); атрибутов style нет (CSP). */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const { el, t, U, Kit } = K;
  const ID = "exits-groups";
  // Ключи формы группы (Kit.rebaseModel): что копится до «Сохранить»
  // new_exits_tier — «Куда встают новые и перенесённые» (РФ-группы Ш2, REV-plan З-2: счётчик правок, «что изменится»,
  // перекладка при конфликте видят и его)
  // layout — шаблон «Расстановки выходов» (3.3.7.21): правка уровней вручную снимает его в черновике (layoutTouch)
  const KEYS = ["fail", "preset", "tiers", "layout", "new_exits_tier", "evict_degraded", "return_to_primary", "night_rebalance", "drop_on_degrade", "per_connection",
    "flap_standby", "rules", "checks.freq", "checks.pace", "checks.speed", "checks.services", "checks.geo"];
  const PRESET_KEYS = ["flap_standby", "evict_degraded", "return_to_primary", "night_rebalance", "drop_on_degrade", "rules"];
  const PRESETS = ["economy", "standard", "strict", "custom"];
  // Ф17: у внутренней группы наборы «Стандарт» (ru_home), «Экономно» (eco), «Строго» (strict) и «Свой» (custom).
  const RU_PRESETS = ["standard", "eco", "strict", "custom"];
  const METHODS = ["even", "best_rtt", "weights", "capacity", "least_conn"];
  const PACE = ["eco", "smart", "fast"];
  const FREQ = [["lazy", null], ["often", 10], ["normal", 30], ["rare", 120], ["custom", null]];
  const SPEED_H = [1, 3, 6, 12, 24];
  const PLAN_UP = 0.25;                                   // плановый тест: отдача — до 1/4 приёма (решение координатора 03.11)
  // отдача идёт только со ссылкой по умолчанию: своя ссылка группы (https://…) — без ↑ (speed.up_target сервера)
  const upOn = (sp) => !(sp && typeof sp.url === "string" && sp.url.indexOf("https://") === 0);
  const MAX_TIERS = 10;                                   // policy.MAX_TIERS (T7 круг 2)
  const RULE_TPL = {                                      // шаблоны условий (SE §7.2)
    rtt: () => rule("rtt", ">", 300, "ms", "degraded", [cond("rtt", "<", 200, "ms")], 2, 5),
    rttNorm: () => rule("rtt", ">", 2, "x_norm", "degraded", [cond("rtt", "<", 1.5, "x_norm")], 5, 10),
    loss: () => rule("loss", ">", 10, "pct", "degraded", [cond("loss", "<", 5, "pct")], 2, 5),
    slow: () => rule("speed", "<", 5, "mbps", "degraded", [cond("speed", ">", 10, "mbps")], 30, 60),
    // «Сервис не открывается» — только с сервисом в проверках группы; «Страна не та» — country != код → ухудшен (§3.3)
    service: (g) => { const sid = (((g && g.checks && g.checks.services) || [])[0] || {}).id || ""; return rule("service", "==", false, "ok", "degraded", [Object.assign(cond("service", "==", true, "ok"), { service: sid })], 5, 10, sid); },
    // «Страна не та»: ожидаемая страна группы (geo.expect или общая страна её выходов) — сразу в обе стороны
    country: (g) => { const iso = expectedCountry(g); return rule("country", "!=", iso, "iso", "degraded", [cond("country", "==", iso, "iso")], 5, 10); },
  };
  function cond(metric, op, value, unit) { return { metric, op, value, unit }; }
  function expectedCountry(g) {
    const ex = g && g.checks && g.checks.geo ? g.checks.geo.expect : "";
    if (typeof ex === "string" && /^[A-Z]{2}$/.test(ex)) return ex;
    const codes = [];
    ((g && g.tiers) || []).forEach((tr) => tr.exits.forEach((id) => { const r = rowOf(id), c = r && r.country ? r.country.was || r.country.code : ""; if (c && codes.indexOf(c) < 0) codes.push(c); }));
    return codes.length === 1 && /^[A-Z]{2}$/.test(codes[0]) ? codes[0] : "";
  }
  function rule(metric, op, value, unit, then, back, leave, ret, service) {
    const c = cond(metric, op, value, unit);
    if (service !== undefined) c.service = service;
    return { id: "r-" + Math.random().toString(16).slice(2, 8), name: "", enabled: true, exits: "all", when: { match: "all", conds: [c], hold: { minutes: leave } },
      then, back: { match: "all", conds: back, hold: { minutes: ret }, manual: false }, push: true };
  }
  // Ключи, которые часть собирает из кодов сервера и своих списков (состояние, набор, способ выбора, причина…): тексты
  // берутся только из этого списка — неизвестный код не показывает ключ на экране
  const DYN_KEYS = new Set([
    "ep.preset.economy", "ep.preset.standard", "ep.preset.strict", "ep.preset.custom", "ep.preset.compat",
    "ep.presetD.economy", "ep.presetD.standard", "ep.presetD.strict", "ep.presetD.custom", "ep.presetD.compat",
    "ep.presetRu.standard", "ep.presetRu.eco", "ep.presetRu.strict",
    "ep.presetRuD.standard", "ep.presetRuD.eco", "ep.presetRuD.strict",
    "ep.method.even", "ep.method.best_rtt", "ep.method.weights", "ep.method.capacity", "ep.method.least_conn", "ep.freq.lazy",
    "ep.pace.eco", "ep.pace.smart", "ep.pace.fast", "ep.paceD.eco", "ep.paceD.smart", "ep.paceD.fast",
    "ep.freq.often", "ep.freq.normal", "ep.freq.rare", "ep.freq.custom", "ep.freqD.lazy", "ep.freqD.often",
    "ep.freqD.normal", "ep.freqD.rare", "ep.cond.rtt", "ep.cond.loss", "ep.cond.jitter", "ep.cond.speed",
    "ep.cond.service", "ep.cond.country", "ep.unit.ms", "ep.unit.pct", "ep.unit.x_norm", "ep.unit.mbps",
    "ep.then.degraded", "ep.then.standby", "ep.then.remove", "ep.then.push", "ep.tpl.rtt", "ep.tpl.rttNorm",
    "ep.tpl.loss", "ep.tpl.slow", "ep.tpl.service", "ep.tpl.country", "ep.cond.traffic", "ep.unit.gb_day", "ep.unit.gb_month", "ep.key.fail", "ep.key.preset", "ep.key.tiers", "ep.key.new_exits_tier", "ep.key.evict_degraded",
    "ep.key.return_to_primary", "ep.key.night_rebalance", "ep.key.drop_on_degrade", "ep.key.per_connection",
    "ep.key.flap_standby", "ep.key.rules", "ep.key.checks_freq", "ep.key.checks_pace", "ep.key.checks_speed", "ep.key.checks_services",
    "ep.key.checks_geo", "ep.warn.fail_direct", "ep.warn.xray_restart", "ep.warn.pins_move",
    "ep.warn.flap_standby_on", "ep.sp.max_mb", "ep.sp.max_s", "ep.sp.budget_day_mb", "ep.sp.budget_month_gb",
    "ep.sp.only_quiet", "ep.spH.max_mb", "ep.spH.max_s", "ep.spH.budget_day_mb", "ep.spH.budget_month_gb",
    "ep.spH.only_quiet", "ep.st.ok", "ep.st.degraded", "ep.st.standby", "ep.st.off", "ep.st.unknown", "ep.st.nodata",
    "ep.st.dead", "ep.metric.rtt", "ep.metric.loss", "ep.metric.jitter", "ep.metric.speed", "ep.metric.traffic",
    "ep.metric.country", "ep.metric.country_changed", "ep.metric.service", "ep.op.gt", "ep.op.lt", "ep.op.eq", "ep.op.ne", "ep.why.rule", "ep.why.dead", "ep.why.sub_confirm", "ep.why.manual_standby",
    "ep.why.manual_maintenance", "ep.why.quota", "ep.why.disabled", "ep.why.country", "ep.why.unstable", "ep.why.filtered", "ep.quotaAction.remove", "ep.quotaAction.standby",
    "ep.quotaAction.push", "ep.whyT.rule", "ep.whyT.dead", "ep.whyT.disabled", "ep.whyT.country", "ep.whyT.sub_confirm",
    "ep.whyT.manual_standby", "ep.whyT.manual_maintenance", "ep.whyT.quota", "ep.whyT.unstable", "ep.whyT.filtered", "ep.filtered",
    "ep.preset.ru_home", "ep.presetD.ru_home", "ep.methodInfo.even", "ep.methodInfo.best_rtt", "ep.methodInfo.weights", "ep.methodInfo.capacity", "ep.methodInfo.least_conn",
    "ep.method.manual", "ep.methodInfo.manual", "ep.ord.note.rtt", "ep.ord.note.x_norm", "ep.ord.note.weights", "ep.ord.note.capacity",
    "ep.ord.note.even", "ep.ord.note.per_connection", "ep.ord.note.least_conn", "ep.ord.why.degraded", "ep.ord.why.standby", "ep.ord.why.off", "ep.ord.why.unknown",
    "ep.ord.why.nometric",
    "ep.scn.t.standard", "ep.scn.t.custom", "ep.scn.t.economy", "ep.scn.t.eco", "ep.scn.t.strict", "ep.scn.t.compat", "ep.scn.t.ru_home",
    "ep.scn.line.economy", "ep.scn.line.eco", "ep.scn.line.strict", "ep.scn.line.compat", "ep.scn.line.ru_home",
    // 3.3.7.21 «Расстановка выходов»: семейство, протоколы и ноды правила
    "ep.key.layout", "ep.lay.famL.any", "ep.lay.famL.v6", "ep.lay.famL.v4", "ep.lay.fam.v6", "ep.lay.fam.v4", "ep.lay.scopeL.all", "ep.lay.scopeL.first", "ep.lay.scopeL.each", "ep.lay.scope.first", "ep.lay.scope.each", "ep.lay.cls.awg31", "ep.lay.cls.awg20", "ep.lay.cls.awg_old", "ep.lay.cls.wg", "ep.lay.cls.vless_tls", "ep.lay.cls.vless_reality", "ep.lay.cls.vless", "ep.lay.cls.other"
  ]);
  const has = (k) => DYN_KEYS.has(k);
  const tk = (prefix, code, vars) => (has(prefix + code) ? t(prefix + code, vars) : String(code === undefined || code === null ? "" : code));
  const copy = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  // ── данные ─────────────────────────────────────────────────────────────────────────────────────────────────────
  const pol = () => (K.R.policy && K.R.policy.data) || null;
  const rows = () => (K.R.exits && K.R.exits.loaded && K.R.exits.data ? K.R.exits.data.rows : []);
  const rowOf = (id) => rows().find((r) => r.id === id) || null;
  const exitsKnown = () => !!(K.R.exits && K.R.exits.loaded);
  // выход ноды, ряда которого в пуле ещё нет (политика с ним пришла раньше списка выходов: ноду только поставили), —
  // имя, которое у него будет в пуле: where записи ноды (как «Все выходы» и мастер, Н-112, Н-123), а не id
  const nodeWhere = (id) => { const R = K.R.nodes, d = R && R.loaded && !R.missing ? R.data : null;
    for (const n of (d && d.nodes) || []) for (const e of n.exits || []) if (e.id === id && e.where) return e.where;
    return ""; };
  const exitName = (id) => { const r = rowOf(id); return r ? r.name : nodeWhere(id) || id; };
  // Н-129 (круг 16): выход ноды с автоименем (пул: «AmneziaWG 2.0 · адрес», name_short — «AmneziaWG 2.0») — где он:
  // название ноды, которое дал человек, и IPv4 / IPv6, иначе адрес (как столбец «Адрес» «Всех выходов»). Режим стрима —
  // без адреса (слово IPv4 / IPv6) и без названия, похожего на адрес (KS.looks). Выход не ноды или со своим именем — []
  const KS = (typeof window !== "undefined" && window.KaskadStream) || null;
  const SM = () => !!(KS && KS.on);
  const ipWord = (r) => (r && (r.ip === "v6" || r.family === 6) ? "IPv6" : r && (r.ip === "v4" || r.family === 4) ? "IPv4" : "");
  // q31: аккуратный чип IPv4 / IPv6 на каждой карточке и в детали выхода (класс .gx-chip.kk-exip из styles.css)
  function ipBadge(r) {
    const w = ipWord(r);
    if (!w) return null;
    const c = U.chip(w, w === "IPv6" ? "accent" : "default", { nodot: true });
    c.classList.add("kk-exip");
    c.setAttribute("data-ip-fam", w === "IPv6" ? "6" : "4");
    return c;
  }
  // o04: человеческие статусы рядов вместо технарских P1 / P2
  // First place on a backup tier does not mean the group sends new devices there.
  const rankStatus = (ri, reserve) => reserve ? t("ep.ord.st.reserveN", { n: ri + 1 }) :
    (ri <= 0 ? t("ep.ord.st.active") : ri === 1 ? t("ep.ord.st.standby") : t("ep.ord.st.standbyN", { n: ri }));
  const rankStatusTip = (ri, reserve) => t(reserve ? "ep.ord.st.reserveT" : ri <= 0 ? "ep.ord.st.activeT" : "ep.ord.st.standbyT");
  // q27: per-exit mute_notify из policy.exit_prefs (сохраняется через PUT /api/gw/exits/<id>)
  const exitMuteOf = (id) => {
    const p = pol(), ep = p && p.policy && p.policy.exit_prefs;
    if (ep && ep[id] && typeof ep[id].mute_notify === "boolean") return ep[id].mute_notify;
    const r = rowOf(id);
    return !!(r && r.muteNotify);
  };
  // Делегирование в app.js K.req (сохраняет AbortController-таймауты и окно 401 после слияния с 1D-R2);
  // локальный fetch-фолбек используется только в автономных тестах без K.req.
  const enc = encodeURIComponent;
  async function panelReq(method, path, body, opts) {
    if (typeof K.req === "function") return K.req(method, path, body, opts);
    const o = opts || {};
    const base = typeof K.base === "string" ? K.base : "/";
    const url = path.charAt(0) === "/" ? (base.endsWith("/") ? base : base + "/") + path.slice(1) : path;
    const headers = { Accept: "application/json", "X-Kaskad-Lang": K.lang || "ru" };
    if (method !== "GET") {
      headers["X-Kaskad-Admin"] = "1";
      if (body !== undefined) headers["Content-Type"] = "application/json";
    }
    const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), o.timeout || (method === "GET" ? 15000 : 45000)) : null;
    const doF = K.mock && K.mock() && typeof window !== "undefined" && window.KASKAD_MOCK && window.KASKAD_MOCK.fetch
      ? window.KASKAD_MOCK.fetch : fetch;
    let res;
    try {
      res = await doF(url, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined,
        credentials: "same-origin", cache: "no-store", signal: ctl ? ctl.signal : undefined });
    } finally {
      if (timer) clearTimeout(timer);
    }
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
    if (!res.ok || (data && data.ok === false)) {
      const err = new Error((data && data.error) || ("HTTP " + res.status));
      err.status = res.status; err.code = data ? data.code : null; err.data = data ? data.data : null; err.body = data;
      throw err;
    }
    return data === null ? {} : data;
  }
  const exitEditReq = (id, b, dry) => panelReq("PUT", "/api/gw/exits/" + enc(id) + "/edit" + (dry ? "?dry=1" : ""), b);
  const gwMediaReq = (stage) => panelReq("GET", "/api/gw/media" + (stage ? "?stage=" + enc(stage) : ""));
  const PROBE_DEFAULTS = [];
  let mockProbeCustom = null;
  async function probeTargetsReq(method, body) {
    const call = typeof K.api === "function" ? (m, p, b) => K.api(m, p, b) : (m, p, b) => panelReq(m, p, b);
    try {
      return await call(method, "/api/gw/exits/probe-targets", body);
    } catch (e) {
      if ((K.mock && K.mock()) || (e && e.status === 404)) {
        if (method === "POST") {
          const list = body && Array.isArray(body.targets) ? body.targets.map((x) => String(x || "").trim()).filter(Boolean) : [];
          mockProbeCustom = body && body.reset ? null : (list.length ? list.slice(0, 8) : null);
        }
        return {
          ok: true,
          custom: !!(mockProbeCustom && mockProbeCustom.length),
          targets: mockProbeCustom && mockProbeCustom.length ? mockProbeCustom.slice() : PROBE_DEFAULTS.slice(),
          defaults: PROBE_DEFAULTS.slice(),
          path: "/etc/kaskad/probe_targets.json",
        };
      }
      throw e;
    }
  }
  function openProbeTargetsDialog() {
    const box = el("div", { class: "gx-stack", "data-probe-targets": "1" },
      typeof U.skel === "function" ? U.skel(2) : el("div", { class: "gx-desc", text: "..." }));
    const d = K.openDialog({ icon: "sliders", size: "560px", title: t("ep.probeTitle"), sub: t("ep.probeSub"), blocks: [box] });
    let busy = false;
    let state = { custom: false, targets: PROBE_DEFAULTS.slice(), defaults: PROBE_DEFAULTS.slice(), path: "/etc/kaskad/probe_targets.json" };
    let draftText = "";
    let errText = "";
    const parseLines = (raw) => String(raw || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    function renderModal() {
      const chip = U.chip(t(state.custom ? "ep.probeCustom" : "ep.probeDefault"), state.custom ? "accent" : "default", { nodot: true });
      const pathChip = U.chip(state.path || "/etc/kaskad/probe_targets.json", "default", { nodot: true, mono: true });
      const bar = el("div", { class: "gx-toolbar" }, chip, pathChip);
      const ta = U.input({
        tag: "textarea", rows: 5, mono: true, value: draftText, dis: busy,
        ph: "/generate_204",
        aria: t("ep.probeField"),
      });
      ta.setAttribute("data-probe-input", "1");
      ta.addEventListener("input", () => { draftText = ta.value; });
      const fld = U.field(t("ep.probeField"), ta, { hint: t("ep.probeHint") });
      const errNode = errText ? U.al("danger", errText, "") : null;
      box.replaceChildren(...[U.p(t("ep.probeDesc")), bar, fld, errNode].filter(Boolean));
      const cancelBtn = U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true });
      const resetBtn = U.btn(t("ep.probeReset"), "tertiary", async () => {
        if (busy) return;
        busy = true; errText = ""; renderModal();
        try {
          const res = await probeTargetsReq("POST", { targets: [], reset: true });
          if (res && typeof res === "object") state = Object.assign({}, state, res);
          draftText = (state.targets || PROBE_DEFAULTS).join("\n");
          if (typeof K.toast === "function") K.toast(t("ep.probeResetOk"), "", "success");
        } catch (e) {
          errText = (e && e.message) || "Error";
        }
        busy = false;
        renderModal();
      }, { md: true });
      resetBtn.setAttribute("data-probe-reset", "1");
      resetBtn.disabled = busy;
      const saveBtn = U.btn(t("c.save"), "primary", async () => {
        if (busy) return;
        const urls = parseLines(draftText);
        if (urls.length > 8) { errText = t("ep.probeErrMax"); renderModal(); return; }
        if (urls.some((u) => !/^https?:\/\/\S+$/i.test(u))) { errText = t("ep.probeErrUrl"); renderModal(); return; }
        busy = true; errText = ""; renderModal();
        try {
          const res = await probeTargetsReq("POST", { targets: urls });
          if (res && typeof res === "object") state = Object.assign({}, state, res);
          if (typeof K.toast === "function") K.toast(t(urls.length ? "ep.probeSaved" : "ep.probeResetOk"), "", "success");
          busy = false;
          d.close();
          return;
        } catch (e) {
          errText = (e && e.message) || "Error";
        }
        busy = false;
        renderModal();
      }, { md: true });
      saveBtn.setAttribute("data-probe-save", "1");
      saveBtn.disabled = busy;
      if (typeof d.setFoot === "function") d.setFoot([cancelBtn, resetBtn, saveBtn].filter(Boolean));
    }
    probeTargetsReq("GET").then((res) => {
      if (res && typeof res === "object") state = Object.assign({}, state, res);
      draftText = (Array.isArray(state.targets) && state.targets.length ? state.targets : PROBE_DEFAULTS).join("\n");
      renderModal();
    }, (e) => {
      draftText = PROBE_DEFAULTS.join("\n");
      errText = (e && e.message) || "";
      renderModal();
    });
    return d;
  }
  const exitWhere = (r) => {
    if (!r || !r.node || !r.nameShort || r.nameShort === r.name) return [];
    const nd = r.node, nm = nd.name && nd.name !== nd.host ? nd.name : "";
    if (nm && !(SM() && KS.looks(nm))) return [nm, ipWord(r)].filter(Boolean);
    return [SM() ? ipWord(r) : r.addr || nd.host || ipWord(r)].filter(Boolean);
  };
  // колонка «Нода» таблицы уровней (владелец 13.11): у выхода ноды — название, которое ей дал человек, иначе её IPv4
  // (IPv6 — если v4 нет; запись ноды K.R.nodes, адрес ноды в ряду пула); у ключа не с ноды (добавлен руками, из
  // подписки) — адрес сервера ключа (IPv4 первым), иначе пусто («—»). → { name, addr } — одно из двух. Новых запросов нет
  const isV4 = (s) => /^\d{1,3}(\.\d{1,3}){3}$/.test(s);
  const addrHost = (a) => { const s = String(a || "").trim(), m = /^\[([^\]]+)\](?::\d+)?$/.exec(s);
    return m ? m[1] : s.split(":").length === 2 ? s.slice(0, s.lastIndexOf(":")) : s; };
  const pickAddr = (xs) => { const a = xs.filter(Boolean).map(String); return a.find(isV4) || a.find((x) => x.indexOf(":") >= 0) || a[0] || ""; };
  const exitNode = (r) => {
    if (!r) return { name: "", addr: "" };
    const nd = r.node;
    if (!nd) return { name: "", addr: pickAddr([r.host, addrHost(r.addr)]) };
    const R = K.R.nodes, d = R && R.loaded && !R.missing ? R.data : null, n = ((d && d.nodes) || []).find((x) => x.id === nd.id) || null;
    const nm = (n && n.name) || (nd.name && nd.name !== nd.host ? nd.name : "");
    return nm ? { name: nm, addr: "" } : { name: "", addr: pickAddr([n && n.addr4, nd.host, n && n.host, n && n.addr6]) };
  };
  // ячейка «Нода»: целиком — в подсказке; режим стрима — имя остаётся (похожее на адрес — как адрес), адрес — маской с
  // «глазом», как столбец «Адрес» «Всех выходов» (KS.secret: значения нет в DOM, пока его не показали)
  function nodeCell(r) {
    const x = exitNode(r), v = x.name || x.addr;
    if (!v) return el("span", { class: "ko-node is-none", text: "—" });
    if (SM() && (x.addr || KS.looks(x.name))) { const s = KS.secret(v, { what: t("stm.w.addr") }); return el("span", { class: "ko-node" }, s.el, s.eye); }
    return el("span", { class: "ko-node" + (x.addr ? " gx-mono" : ""), text: v, title: v });
  }
  // имя выхода в фишках и списках «Расстановки»: выход ноды — «AmneziaWG 2.0 · Нода · IPv6» (две ноды различимы и в
  // режиме стрима), остальные — имя пула (exitName)
  const exitTag = (id) => { const r = rowOf(id), w = exitWhere(r); return w.length ? [r.nameShort].concat(w).join(" · ") : exitName(id); };
  const groupOf = (gid) => { const p = pol(); return p ? p.policy.groups.find((g) => g.id === gid) || null : null; };
  const groupLabel = (gid) => { const f = forms[gid]; const g = f ? f.draft : groupOf(gid); return g ? g.label || (g.id === "main" ? t("ep.main") : g.name || g.id) : gid; };
  const tierLabel = (tr, i) => tr.name || t("ep.tierN", { n: i + 1 });
  const readRev = () => { const p = pol(); return p ? p.rev : null; };
  // T-3318-recheck-fix2 №3: перенос оборвался без ответа (перезапуск шлюза внутри запроса) — в свежем списке выход уже в
  // группе цели (Kit.confirmAction o.applied: тост «перенесён», а не «Нет связи… повторите» с 409 на повторе)
  const movedTo = (id, gid, tier, fromTier) => () => K.load("exits").then(() => {
    const r = rowOf(typeof id === "function" ? id() : id);
    if (!r || r.group !== gid) return false;
    const to = typeof tier === "function" ? tier() : tier;
    return !to ? true : to === "new" ? !!r.tier && r.tier !== fromTier : r.tier === to;
  });
  const movedText = (how) => (how === "applied" ? t("kit.appliedCut") : "");
  // тост итога кнопок «сразу» (перенос, удаление группы и ключа, «Стандарт», «В запас»…) — после перечитывания
  // (fresh.then), не рядом с прежней карточкой (бэклог 3.3.7.18, T-3318-recheck2)
  // имя протокола выхода через xray — как exits.PROTO_TITLES сервера и EXIT_PROTO ядра: «Hysteria2», не заглавными (бриф
  // fix п. 6); вид 3.3.5 «vless» и xray без протокола — VLESS; неизвестное — как есть, без заглавных
  const PROTO_TITLE = { vless: "VLESS", hysteria2: "Hysteria2", shadowsocks: "Shadowsocks", trojan: "Trojan", vmess: "VMess", trusttunnel: "TrustTunnel", socks5: "SOCKS5", http: "HTTP" };
  const protoText = (r) => { const p = String(r.proto || (r.kind === "xray" ? "vless" : r.kind) || ""); return PROTO_TITLE[p] || p; };
  const kindText = (r) => r.proto === "socks5" || r.proto === "http" ? K.exitKindText(r)
    : r.kind === "awg" ? "AmneziaWG" + (r.version ? " " + r.version : "") : r.wg ? "WireGuard" : protoText(r);

  // ── формы групп (base_rev, base, draft) ──────────────────────────────────────────────────────────────────────
  const forms = Object.create(null);                     // gid -> {base, draft, rev, sb, list: [правки «Применить снова»], what, open}
  // раскрыто (сразу + без «Отменить» — вид экрана; по умолчанию всё свёрнуто, UI-A2): карточка группы, её второй
  // уровень «Поведение и проверки», полный текст строки про адреса сайтов, «Что изменится» плашки «Появились группы»
  const open = Object.create(null);
  const MORE_OPEN = Object.create(null);
  const DNS_OPEN = Object.create(null);
  let hintMoreOpen = false;
  const dirtyOf = (gid) => { const f = forms[gid]; return !!f && !f.gone && (Kit.dirtyKeys(f.base, f.draft, KEYS).length > 0 || f.list.length > 0); };
  // «Тест скорости — общее на сервер» с круга 1 Т1 — в «Настройки › Проверка сервера» (его правки спрашивают там)
  const anyDirty = () => Object.keys(forms).some(dirtyOf) || exDirty();
  // причина неактивности кнопок «сразу» над выходом (его группа и группа-цель): несохранённые правки
  const unsavedWhy = (...gids) => (gids.some((g) => g && dirtyOf(g)) ? t("kit.unsavedFirst") : "");
  function formOf(g, rev) {
    let f = forms[g.id];
    if (!f) { f = forms[g.id] = { base: copy(g), draft: copy(g), rev, list: [], what: null, card: null, sb: null }; return f; }
    return f;
  }
  // Имя группы — вне rev (rev.fingerprint сервера) и пишется само (PUT gw/groups/<gid>, «Переименовать»): rev после него
  // тот же, и форма с прежним rev держала прежнее имя — шапка карточки (groupLabel по черновику) показывала старое, пока
  // не сохранили состав или набор (3.3.7.18 В3). Имя и подпись — всегда из свежих данных, в основе и в черновике:
  // в KEYS их нет, правок формы и «Что изменится» это не трогает
  const NAME_KEYS = ["name", "label"];
  function syncName(f, fresh) {
    [f.base, f.draft].forEach((x) => NAME_KEYS.forEach((k) => { if (fresh[k] === undefined) delete x[k]; else x[k] = copy(fresh[k]); }));
  }
  // Свежие данные (после чтения): форма без правок — берёт их; с правками и другой rev — перекладка (SE §7)
  function syncForms() {
    const p = pol();
    if (!p) return;
    Object.keys(forms).forEach((gid) => {
      const f = forms[gid], fresh = p.policy.groups.find((g) => g.id === gid) || null;
      if (fresh && !f.gone) syncName(f, fresh);
      if (f.rev === p.rev && fresh) return;
      if (f.sb && f.sb.saving()) return;                 // своё «Сохранить» в полёте — перекладка по его исходу
      if (!dirtyOf(gid)) {
        if (!fresh) { delete forms[gid]; return; }
        f.base = copy(fresh); f.draft = copy(fresh); f.rev = p.rev; f.list = []; f.what = null;
        return;
      }
      rebase(gid, fresh, p.rev);
    });
  }
  function rebase(gid, fresh, rev) {
    const f = forms[gid];
    const r = Kit.rebaseModel(f.base, f.draft, fresh, KEYS);
    if (r.mode === "gone") { f.gone = true; if (f.sb) f.sb.gone(); return r; }
    f.base = copy(fresh); f.rev = rev; f.draft = r.draft;
    if (r.mode === "list") {
      f.list = r.edits;
      const what = Kit.changedWhat(r.what, exitName);
      f.listText = t("ep.changedList", { g: groupLabel(gid), what: what ? ": " + what : "" });
    }
    return r;
  }

  // ── записи ──────────────────────────────────────────────────────────────────────────────────────────────────────
  const reread = () => K.loadAll(["policy", "exits", "overview"]);
  // тело PUT /api/gw/policy: сохранённая политика, в ней — только изменённая группа (другие группы не трогаются)
  function policyBody(gid) {
    const p = pol(), f = forms[gid];
    const doc = copy(p.policy);
    doc.groups = doc.groups.map((g) => (g.id === gid ? stripLabels(copy(f.draft)) : stripLabels(g)));
    return { policy: doc, rev: f.rev };
  }
  function stripLabels(g) { delete g.label; (g.tiers || []).forEach((tr) => delete tr.label); return g; }
  // «мимо выходов» (REV-direct-consent-all С2): «напрямую» при отказе группы, перенос выхода в такую группу, удаление
  // группы с переводом в неё (или «напрямую») сервер пишет только с direct_ok — 409 direct_ok → окно «Пускать
  // напрямую?» со списком сервера (K.directAsk) и повтор с согласием (yes — его значение: у DELETE оно в адресе, «1»);
  // «Отмена» — отказ сервера остаётся ошибкой записи, полоса говорит его
  const withConsent = (send, b, yes = true) => send(b).catch((e) => (e && e.status === 409 && e.code === "direct_ok" && !b.direct_ok
    ? K.directAsk(e).then((ok) => { if (!ok) throw e; return send(Object.assign({}, b, { direct_ok: yes })); }) : Promise.reject(e)));
  const impact = (extra) => (res) => Kit.impactLines(res, { group: groupLabel, warn: (c) => (has("ep.warn." + c) ? t("ep.warn." + c) : ""), extra });

  // ── кусочки интерфейса ─────────────────────────────────────────────────────────────────────────────────────────
  const STATE_TONE = { ok: "success", degraded: "warning", standby: "default", off: "danger", unknown: "default", nodata: "default" };
  const stateChip = (r) => {
    const c = U.chip(tk("ep.st.", r.pstate || "unknown"), STATE_TONE[r.pstate] || "default");
    return r.pstate === "standby" ? infoPop(c, t("ep.standbyInfoT"), t("ep.standbyInfo"), null, "gx-pop--l") : c;
  };
  // Подсказка-окошко (макет it1 Д3: gx-ib / gx-pop): видна на наведении и фокусе, нажатие закрепляет (касание), Esc —
  // закрыть. trig — кнопка ⓘ или метка (метке даётся tabindex=0 и role=button); title — заголовок, text — строка, list —
  // [[название, текст]]
  function infoPop(trig, title, text, list, cls) {
    const pop = el("div", { class: "gx-pop" + (cls ? " " + cls : ""), role: "tooltip", id: "gx-pop-" + (++popSeq) },
      title ? el("span", { class: "gx-pop__t", text: title }) : null, ...[].concat(text || []).map((x) => el("span", { text: x })),
      list ? el("ul", { class: "gx-pop__l" }, ...list.map((x) => el("li", null, el("b", { text: x[0] }), el("span", { text: x[1] })))) : null);
    if (trig.tagName !== "BUTTON") { trig.setAttribute("tabindex", "0"); trig.setAttribute("role", "button"); }
    trig.setAttribute("aria-describedby", pop.id);
    trig.setAttribute("aria-expanded", "false");
    const w = el("span", { class: "gx-popw" }, trig, pop);
    const set = (on) => { w.classList.toggle("is-pop", on); trig.setAttribute("aria-expanded", String(on)); };
    trig.addEventListener("click", (ev) => { ev.stopPropagation(); set(!w.classList.contains("is-pop")); });
    trig.addEventListener("keydown", (ev) => { if (ev.key === "Escape") set(false); else if ((ev.key === "Enter" || ev.key === " ") && trig.tagName !== "BUTTON") { ev.preventDefault(); set(!w.classList.contains("is-pop")); } });
    trig.addEventListener("blur", () => set(false));
    return w;
  }
  let popSeq = 0;
  // ⓘ у «Способ выбора»: общая строка и по строке на способ (тексты сверены с ядром, R-it1-logic «Тексты для Claude Design»);
  // «По порядку (вручную)» — флаг уровня поверх способа (PLAN-order §3)
  // 3.3.7.16 (доска r1): у зарубежной группы подсказка «Уровней» — одна строка (ep.tiersLine), прежние две (что такое
  // уровни и группа) — здесь, первыми абзацами
  function methodInfo(more) {
    const b = el("button", { type: "button", class: "gx-ib", "aria-label": t("ep.methodInfoL") }, K.icon("circle-info", 14));
    // заголовок подсказки — «Способ выбора»: в полосе уровня подписи у поля нет (таблица уровней 13.11: полоса тише)
    return infoPop(b, t("ep.method"), (more ? [t("ep.tiersText"), t("ep.groupVsTier")] : []).concat([t("ep.methodInfo")]), METHODS.concat(["manual"]).map((m) => [t("ep.method." + m), t("ep.methodInfo." + m)]));
  }
  // ряды «силы» групп из живых данных — в ключе перерисовки «Групп» (PLAN-order Ш5)
  const ranksSig = () => { const lg = K.liveMark ? K.liveMark("groups") : null; return lg ? JSON.stringify(Object.keys(lg).map((k) => [k, (lg[k] && lg[k].ranks) || null])) : ""; };
  function swLive(title, desc, get, set, o = {}) {
    const b = U.sw(title, desc, get(), null, o);
    b.addEventListener("click", () => { if (b.disabled) return; const v = !get(); set(v); b.setAttribute("aria-checked", String(v)); });
    return b;
  }
  function radioLive(items, get, set, o = {}) {
    const n = U.radio(items.map((it) => ({ title: it.title, desc: it.desc, note: it.note, chips: it.chips, on: get() === it.v, dis: it.dis, pick: () => {} })), o);
    Array.from(n.children).forEach((b, i) => b.addEventListener("click", () => {
      if (items[i].dis) return;
      set(items[i].v);
      Array.from(n.children).forEach((x, j) => x.setAttribute("aria-checked", String(i === j)));
    }));
    return n;
  }
  const sub = (title, text) => el("div", { class: "kk-eg-sub" }, el("h3", { class: "kk-eg-h3", text: title }), text ? el("span", { class: "gx-desc", text }) : null);
  const numIn = (value, min, max, aria, onSet) => {
    const i = U.input({ value, aria, type: "number", num: true, im: "numeric" });
    i.min = String(min); i.max = String(max);
    i.addEventListener("input", () => { const v = Number(i.value); const ok = i.value !== "" && v >= min && v <= max; i.setAttribute("aria-invalid", ok ? "false" : "true"); onSet(ok ? v : null); });
    return i;
  };

  // ── «Включить «Стандарт»» и сброс — окно со строкой «что изменится» (SE §7.1, §7.9 reset) ─────────────────────
  // у группы несохранённые правки — «Включить «Стандарт»» неактивна и в окне (SE §7: кнопки «сразу» над объектом формы)
  function presetDialog(gid, preset) {
    if (unsavedWhy(gid)) return;
    let ca = null;
    const d = K.openDialog({ icon: "shield-check", title: t("ep.stdTitle", { g: groupLabel(gid) }), blocks: [U.p(t("ep.stdText"))], onClose: () => { if (ca) actionsLive.delete(ca); } });
    ca = track(Kit.confirmAction({ label: t("ep.stdBtn"), anywayLabel: t("ep.stdBtnLow"), kind: "tertiary", md: true,
      dis: () => unsavedWhy(gid), readRev, reread, dry: () => K.API.policy.reset({ preset, group: gid }, true),
      run: (rev) => K.API.policy.reset({ preset, group: gid, rev }), impact: impact([t("ep.stdLine")]),
      onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok") { d.close(); fresh.then(() => K.toast(t("ep.stdDone"), "", "success")); } } }));
    d.body.append(ca.el);
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
    ca.open();
  }
  // «Оставить как раньше»: только флаг плашки (POST /api/gw/policy/hint-seen, вне версии — как имена) — без записи
  // политики и без применения шлюза (REV-s1-t8-a З-8); повторное нажатие, пока запрос в пути, ничего не шлёт
  function hintDismiss(ev, b) {
    if (!b || b.disabled) return;
    b.disabled = true; b.setAttribute("aria-busy", "true");
    K.API.policy.hintSeen().then(() => reread(), (e) => {
      b.disabled = false; b.removeAttribute("aria-busy");
      K.toast(t("kit.failed"), (e && e.message) || "", "danger");
    });
  }
  // «Включить «Стандарт»» (плашка и карточка «Как раньше»): неактивна, пока у группы несохранённые правки
  function stdBtn(gid, kind, acc) {
    const b = U.btn(t("ep.stdBtn"), kind, () => presetDialog(gid, "standard"));
    b.dataset.egStd = gid;
    if (acc) b.dataset.egAcc = acc;
    const w = unsavedWhy(gid); b.disabled = !!w; b.title = w;
    return b;
  }

  // ── «Разложить заново» (F14; Claude Design «Разложить заново» r1, HANDOFF-regroup) ──────────────────────────────────
  // Ночная перебалансировка сейчас, для одной группы. Кнопка — справа в строке «Уровни» (на узкой части — под
  // пояснением); подтверждение — на месте под строкой (телефон — лист снизу): «сейчас / после» полосками по выходам,
  // итог и «кто куда» из прогона POST …/regroup {dry: true} (ничего не пишет), строка сервера, «Отмена · Разложить».
  // «Разложить» — запрос сборщику: ответ сразу {accepted}, итог — событием group_regrouped ленты (тост — ядро), затем
  // выходы перечитываются; изменившиеся числа «Устройств» — подложкой kk-rg-upd до следующего чтения выходов. Отказы,
  // которые панель знает до нажатия, — кнопка aria-disabled (остаётся в фокусе) и причина строкой; остальные — 409
  // после нажатия той же строкой (кнопка доступна: когда условие пройдёт, панель не знает).
  const RG_ROWS = 3;                       // строк «кто куда» до «Показать ещё» (сервер отдаёт до 50)
  const rg = {};                           // gid -> {open, busy, res, err, blind, more, acc, snap, refused, sheet, seq}
  const rgUpd = {};                        // gid -> {data: K.R.exits.data при подсветке, ids: {exit: true}}
  const rgOf = (gid) => rg[gid] || (rg[gid] = { seq: 0 });
  const rgGroup = (gid) => (forms[gid] ? forms[gid].base : groupOf(gid));
  // причина, по которой раскладывать нельзя, — по сохранённой группе (сервер раскладывает по сохранённым правилам)
  function rgWhy(gid) {
    const g = rgGroup(gid);
    if (!g) return "";
    if (perConn(gid, g)) return t("ep.rg.no.conn");
    if (K.R.gw && K.R.gw.data && K.R.gw.data.enabled === false) return t("ep.rg.no.off");
    const pl = K.liveMark ? K.liveMark("policy") : null;
    if (pl && pl.node_offline) return t("ep.rg.no.offline");
    if ((g.role || "abroad") === "ru" && pl && pl.node_ru_offline) return t("ep.rg.no.ru");
    return unsavedWhy(gid);
  }
  const rgUpdOf = (gid, id) => { const u = rgUpd[gid]; return !!u && u.data === (K.R.exits && K.R.exits.data) && !!u.ids[id]; };
  // кто: «Пользователь — устройство» по людям ядра (R.people раздела «Выходы»), иначе имя устройства из ответа
  function rgWho(m) {
    const p = K.R.people && K.R.people.loaded && K.R.people.data ? K.R.people.data : null;
    const d = p && Array.isArray(p.devices) ? p.devices.find((x) => x.id === m.device) : null;
    const u = d && Array.isArray(p.users) ? p.users.find((x) => x.id === d.user) : null;
    const dev = (d && d.name) || m.name || m.device || "—";
    return u && u.name ? t("ep.rg.move", { who: u.name, device: dev }) : t("ep.rg.moveOne", { device: dev });
  }
  // выходы полосок — в порядке уровней группы, только где устройства есть сейчас или будут; пока считаем — все выходы
  function rgExits(gid, res) {
    const all = exitsOfG(rgGroup(gid));
    if (!res) return all;
    const b = res.before || {}, a = res.after || {};
    const ids = all.filter((id) => (b[id] || 0) + (a[id] || 0) > 0);
    Object.keys(b).concat(Object.keys(a)).forEach((id) => { if (ids.indexOf(id) < 0) ids.push(id); });
    return ids;
  }
  // полоски «сейчас / после»: шкала одна на группу — максимум из всех чисел (HANDOFF, ответ 3)
  function rgBars(gid, res) {
    const ids = rgExits(gid, res), b = (res && res.before) || {}, a = (res && res.after) || {};
    const max = Math.max(1, ...ids.map((id) => Math.max(b[id] || 0, a[id] || 0)));
    const bar = (n, now) => {
      const fill = el("i");
      if (res && n && fill.style) fill.style.width = Math.round((n / max) * 100) + "%";      // CSSOM — CSP это пускает
      return el("span", { class: "kk-rg__bar" + (now ? " kk-rg__bar--now" : "") + (!res || !n ? " is-empty" : "") }, fill);
    };
    return el("div", { class: "kk-rg__g" }, el("div", { class: "kk-rg__bars" },
      el("span", { class: "kk-rg__lg", "aria-hidden": "true" }, el("span", { class: "is-now", text: t("ep.rg.now") }), el("span", { text: t("ep.rg.after") })),
      ids.map((id) => el("div", { class: "kk-rg__row" }, el("span", { class: "kk-rg__n", title: exitName(id), text: exitName(id) }),
        el("span", { class: "kk-rg__pair", "aria-hidden": "true" }, bar(b[id] || 0, true), bar(a[id] || 0, false)),
        res ? el("span", { class: "kk-rg__num" }, (b[id] || 0) + " → ", el("b", { text: String(a[id] || 0) })) : el("span", { class: "kk-rg__num", text: "—" })))));
  }
  // содержимое подтверждения по состоянию: считаем · не удалось (и «без предпросмотра») · переедут · некому
  function rgBox(gid) {
    const s = rgOf(gid);
    const cancel = U.btn(t("c.cancel"), "tertiary", () => rgClose(gid, true));
    const go = (kind, dis) => { const b = U.btn(t("ep.rg.go"), kind, () => rgGo(gid)); b.dataset.rgGo = gid; if (dis) b.setAttribute("aria-disabled", "true"); return b; };
    const box = el("div", { class: "kk-rg" + (s.busy ? " is-busy" : ""), role: "group", "aria-label": t("ep.rg.aria", { g: groupLabel(gid) }), "data-rg-box": gid });
    const foot = (...kids) => el("div", { class: "kk-rg__foot" }, ...kids);
    if (s.busy) {
      box.append(rgBars(gid, null), el("div", { class: "kk-rg__wait", role: "status" }, el("span", { class: "gx-spin gx-spin--sm", "aria-hidden": "true" }), t("ep.rg.wait")),
        foot(cancel, go("primary", true)));
    } else if (s.err) {
      // прогон не удался: «Повторить»; разложить всё равно — вторым подтверждением (кто переедет — неизвестно)
      box.append(U.al("danger", t("ep.rg.err"), s.err, { row: true, btns: [U.btn(t("kit.retry"), "tertiary", () => rgPreview(gid))] }),
        s.blind ? foot(el("span", { class: "kk-rg__q", text: t("ep.rg.blindQ") }), cancel, go("primary"))
          : foot(cancel, U.btn(t("ep.rg.blind"), "tertiary", () => { s.blind = true; rgPaint(gid); })));
    } else if (s.res) {
      const r = s.res, moved = Number(r.moved) || 0;
      const moves = (r.moves || []).filter((m) => m && m.why === "rebalance");      // «кто куда» — те, что в «Переедут»
      const shown = s.more ? moves : moves.slice(0, RG_ROWS);
      const list = moves.length ? el("ul", { class: "kk-rg__list" }, shown.map((m) => el("li", {}, el("span", { class: "kk-rg__who", text: rgWho(m) }),
        el("span", { class: "kk-rg__mv", text: t("ep.rg.path", { from: m.from ? exitName(m.from) : "—", to: m.to ? exitName(m.to) : "—" }) })))) : null;
      const more = moves.length > shown.length ? U.btn(t("ep.moreTrans"), "link", () => { s.more = true; rgPaint(gid); }) : null;
      const sum = el("p", { class: "kk-rg__sum" + (moved ? "" : " is-none"), text: String(r.text || "") });
      const also = r.also ? el("p", { class: "kk-rg__also", text: t("ep.rg.also", { n: K.fmtInt(r.also) }) }) : null;
      // некому — одна строка без полосок, «Разложить» не акцентом (предпросмотр примерный, повтор безвреден)
      if (!moved) box.append(sum, also, foot(cancel, go("tertiary")));
      else box.append(rgBars(gid, r), el("div", { class: "kk-rg__t" }, sum, also, list, more, r.note ? el("p", { class: "kk-rg__note", text: String(r.note) }) : null),
        foot(cancel, go("primary")));
    }
    return box;
  }
  // строка «Уровни» с кнопкой и под ней — подтверждение («Запрос принят…» после нажатия); телефон — лист (rgPaint)
  function rgHead(gid, subEl) {
    const s = rgOf(gid), why = rgWhy(gid), line = why || s.refused || "", whyId = "eg-rgw-" + gid;
    const b = U.btn(t("ep.rg.btn"), "tertiary", () => rgToggle(gid), { icon: "arrow-rotate-right" });
    b.dataset.rg = gid;
    b.setAttribute("aria-expanded", String(!!s.open && !why));
    if (why) b.setAttribute("aria-disabled", "true");
    if (line) b.setAttribute("aria-describedby", whyId);
    if (s.acc) b.setAttribute("aria-busy", "true");
    const row = el("div", { class: "kk-rg-h" }, subEl, b, line ? el("p", { class: "kk-rg-why", id: whyId }, K.icon("circle-info", 14), el("span", { text: line })) : null);
    const acc = s.acc ? el("div", { class: "kk-rg-acc", role: "status" }, el("span", { class: "gx-spin gx-spin--sm", "aria-hidden": "true" }), el("span", { text: s.acc })) : null;
    return [row, acc || (s.open && !why && !K.isPhone() ? rgBox(gid) : null)];
  }
  // перерисовать подтверждение: компьютер — карточку (фокус возвращается на кнопку или «Разложить»), телефон — лист
  function rgPaint(gid, focusSel) {
    const s = rgOf(gid);
    if (s.sheet) {
      const box = rgBox(gid);
      s.sheet.body.replaceChildren(box);
      if (focusSel) { const n = box.querySelector(focusSel); if (n) try { n.focus({ preventScroll: true }); } catch (e) { /* узел ушёл */ } }
      return;
    }
    const f = forms[gid];
    if (!f || !f.card) return;
    // фокус был в карточке (нажали кнопку, «Отмена», «Повторить») — туда же или на focusSel; иначе не трогаем
    const had = document.activeElement && f.card.contains(document.activeElement) ? (focusSel || '[data-rg="' + CSS.escape(gid) + '"]') : null;
    renderCard(gid);
    if (had) focusIn(f.card, had);
  }
  function rgClose(gid, back) {
    const s = rgOf(gid);
    s.open = false; s.seq += 1; s.busy = false;
    const sh = s.sheet; s.sheet = null;
    if (sh) sh.close(null, true);
    rgPaint(gid, back ? '[data-rg="' + CSS.escape(gid) + '"]' : null);
  }
  function rgToggle(gid) {
    const s = rgOf(gid);
    if (rgWhy(gid) || s.acc) return;                       // недоступна (причина строкой) или запрос уже принят
    if (s.open) { rgClose(gid, true); return; }
    s.open = true; s.refused = "";
    if (K.isPhone() && K.openBottom) {
      const g = rgGroup(gid);
      // подпись листа — как в макете (кадр Р2т): уровни · ключи · устройства, без «выбрали: …» (длинное имя группы её
      // вытесняло)
      s.sheet = K.openBottom({ title: t("ep.rg.title", { g: groupLabel(gid) }), sub: g ? ((g.role || "abroad") === "ru" ? ruMeta(g, true) : groupMeta(g)) : "",
        onClose: () => { if (s.sheet) { s.sheet = null; s.open = false; s.seq += 1; s.busy = false; rgPaint(gid); } } });
    }
    rgPreview(gid);
  }
  // 409 (раскладка заморожена, шлюз выключен, по соединениям — то, чего панель не знала) — строкой под кнопкой;
  // 404 — группы уже нет; остальное — в подтверждении с «Повторить»
  function rgFail(gid, e, preview) {
    const s = rgOf(gid);
    if (e && e.status === 409) { s.refused = e.message || ""; rgClose(gid, true); return; }
    if (Kit.errKind(e) === "gone") { rgClose(gid); K.toast(t("kit.goneElse"), "", "danger"); reread(); return; }
    if (preview) { s.err = (e && e.message) || ""; rgPaint(gid); return; }
    K.toast((e && e.message) || t("ep.rg.err"), "", "danger");
    rgPaint(gid, "[data-rg-go]");
  }
  function rgPreview(gid) {
    const s = rgOf(gid), seq = ++s.seq;
    Object.assign(s, { busy: true, res: null, err: "", blind: false, more: false });
    rgPaint(gid, "[data-rg-go]");
    return K.API.groups.regroup(gid, { dry: true }).then((res) => {
      if (s.seq !== seq || !s.open) return;
      s.busy = false; s.res = res || {};
      rgPaint(gid, "[data-rg-go]");
    }, (e) => { if (s.seq !== seq || !s.open) return; s.busy = false; rgFail(gid, e, true); });
  }
  function rgGo(gid) {
    const s = rgOf(gid);
    if (s.busy || s.sending || !s.open) return null;
    s.sending = true;
    const snap = {};
    rgExits(gid, null).forEach((id) => { const r = rowOf(id); snap[id] = r && typeof r.devices === "number" ? r.devices : null; });
    return K.API.groups.regroup(gid, {}).then((res) => {
      s.sending = false; s.snap = snap; s.acc = String((res && res.text) || "");
      const wait = Math.max(30, Number(res && res.wait_s) || 60);
      clearTimeout(s.accTimer);
      // события не было дольше двух сроков (сборщик стоит — придёт «ждал дольше 5 мин») — строка уходит сама
      s.accTimer = setTimeout(() => { if (s.acc) { s.acc = null; rgPaint(gid); } }, wait * 2000);
      rgClose(gid, true);
    }, (e) => { s.sending = false; rgFail(gid, e, false); });
  }
  // итог — событие ленты group_regrouped своей группы: тост показало ядро; перечитать выходы и подсветить числа,
  // которые изменились с момента «Разложить»
  if (K.alertSub) K.alertSub((o) => {
    const a = (o && o.kind === "group_regrouped" && o.args) || null, gid = a && a.group, s = gid ? rg[gid] : null;
    if (!s || !s.acc) return;
    s.acc = null; clearTimeout(s.accTimer);
    const snap = s.snap || {};
    reread().then(() => {
      const ids = {};
      Object.keys(snap).forEach((id) => { const r = rowOf(id), n = r && typeof r.devices === "number" ? r.devices : null; if (n !== null && snap[id] !== null && n !== snap[id]) ids[id] = true; });
      rgUpd[gid] = { data: K.R.exits && K.R.exits.data, ids };
      rgPaint(gid);
    }, () => rgPaint(gid));
  });

  // ── карточка группы ─────────────────────────────────────────────────────────────────────────────────────────────
  function nowLine(g) {
    // «сейчас: уровень N» — уровни, где закреплены устройства группы (их ряды «N устройств»), как на «Схеме» и в
    // kaskadctl gw groups (LV9, стенд 2g: после сбоя первый уровень снова годен, а устройства ждут возврата на другом);
    // никого не закрепили — рабочий уровень сборщика (live.groups), без него — первый уровень с годным или ухудшенным
    // выходом; нет и его — последний шаг (fail)
    const on = g.tiers.map((tr, k) => (tr.exits.some((id) => { const r = rowOf(id); return !!r && typeof r.devices === "number" && r.devices > 0; }) ? tierLabel(tr, k) : null)).filter((x) => x !== null);
    if (on.length) return U.chip(t("ep.nowTier", { n: on.join(", ") }), "success");
    const lg = K.liveMark ? K.liveMark("groups") : null, lv = lg && g.id && lg[g.id] && typeof lg[g.id] === "object" ? lg[g.id] : null;
    let i = lv && lv.active_tier ? g.tiers.findIndex((tr) => tr.id === lv.active_tier && tr.exits.length) : -1;
    if (i < 0) i = g.tiers.findIndex((tr) => tr.exits.some((id) => { const r = rowOf(id); return r && r.enabled && (r.pstate === "ok" || r.pstate === "degraded"); }));
    if (i >= 0) return U.chip(t("ep.nowTier", { n: tierLabel(g.tiers[i], i) }), "success");
    // HUNT-user U-7: a group with no exit and devices on it — red, as «все выходы недоступны» (the empty «Основная» had
    // no mark while its 5 devices had no internet); with no device — nothing to say
    if (!g.tiers.some((tr) => tr.exits.length)) { const n = devicesIn(g, true); return n ? U.chip(K.tn(g.fail === "direct" ? "ep.nowEmptyDirect" : "ep.nowEmpty", n), "danger") : null; }
    // «… — с ЧЧ:ММ» (не сегодня — с датой, REV-s1-t8m П-3): последняя смена состояния среди выходов группы (с неё не
    // осталось ни одного годного); выключенный для шлюза — без своего времени (его since — проверок до выключения,
    // HUNT-user U-7: «с 13.11» у выключенного сейчас), как в карточке выхода
    // one rule with the devices' marks (K.groupDownSince, REV-26-user З-2/П-1): the collector's step time when later
    const since = K.groupDownSince(g.id, lv && lv.since);
    const direct = g.fail === "direct";
    return U.chip(since ? t(direct ? "ep.nowDirectSince" : "ep.nowBlockSince", { t: K.fmtTs(since) }) : t(direct ? "ep.nowDirect" : "ep.nowBlock"), "danger");
  }
  // устройства группы — по маршруту, как в CLI (FIND-scheme LV14): net.group (зарубежная) / ru_net.group (российская) из
  // «Пользователей»; у группы на последнем шаге закреплений нет, а устройства есть. Пока «Пользователи» не пришли — по
  // закреплениям выходов. on — only the devices that are on (the red «нет выходов — N устройств», REV-26-user П-2: a
  // paused device or person is a choice, not «без выхода в интернет»)
  function devicesIn(g, on) {
    const p = K.R.people && K.R.people.loaded && K.R.people.data ? K.R.people.data : null;
    if (p && Array.isArray(p.devices)) {
      const ru = (g.role || "abroad") === "ru";
      const off = on ? new Set((Array.isArray(p.users) ? p.users : []).filter((u) => u && u.enabled === false).map((u) => u.id)) : null;
      return p.devices.filter((d) => { const n = ru ? d.ru_net : d.net; return !!n && n.group === g.id && !(on && (d.enabled === false || off.has(d.user))); }).length;
    }
    let n = 0; g.tiers.forEach((tr) => tr.exits.forEach((id) => { const r = rowOf(id); if (r && r.devices) n += r.devices; })); return n;
  }
  function countExits(g) { return g.tiers.reduce((s, tr) => s + tr.exits.length, 0); }

  // Шапка свёрнутой строки (UI-A2; HANDOFF r3: gx-xc строкой 64): кнопка с именем растянута на всю шапку (::after) —
  // нажатие по свободному месту шапки раскрывает, Enter / пробел — сама кнопка (aria-expanded, aria-controls); кнопки
  // в шапке (карандаш имени) — поверх растяжки. key — ряд, по которому живая перерисовка возвращает фокус (rowFocus ядра).
  // lead — свой значок слева вместо o.icon (внутренняя группа — роутер, K.domMark)
  function foldHead(o) {
    const tog = el("button", { type: "button", class: "kk-eg-tog", "aria-expanded": String(!!o.open), "aria-controls": o.controls, title: o.title, text: o.title });
    tog.addEventListener("click", o.onToggle);
    return el("div", { class: "kk-eg-head", "data-hold-row": o.key },
      o.lead || el("span", { class: "kk-eg-head__ic" }, K.icon(o.icon, 20)),
      el("div", { class: "kk-eg-head__b" }, el("div", { class: "kk-eg-head__t" }, el("h2", { class: "kk-eg-head__n" }, tog), ...(o.after || [])),
        o.meta ? el("div", { class: "kk-eg-head__m", text: o.meta }) : null),
      el("div", { class: "kk-eg-head__s" }, ...(o.state || []).filter(Boolean), o.menu || null, el("span", { class: "kk-eg-chev", "aria-hidden": "true" }, K.icon("chevron-down", 16))));
  }
  // «⋯» шапки группы (круг 1 №29, макет it1 Д3 Г3): «Переименовать · Удалить группу…»; кнопки удаления внизу карточки нет.
  // «Основную» не удалить (ядро: 400 main) — у неё только «Переименовать»
  // data-eg-del — у групп, которые можно удалить: проверки находят по нему меню группы
  function groupMenu(gid) {
    const b = U.menu([{ label: t("kit.rename"), icon: "pencil", on: () => renameGroup(gid) },
      gid !== "main" ? { label: t("ep.delGroupMenu"), icon: "trash-bin", danger: true, sep: true, on: () => delGroupDialog(gid) } : null].filter(Boolean),
    { label: t("ep.groupMenuOf", { g: groupLabel(gid) }), aria: t("ep.groupMenuOf", { g: groupLabel(gid) }), cls: "kk-eg-pen kk-gmw" });
    if (gid !== "main") b.setAttribute("data-eg-del", gid);
    return b;
  }
  // после раскрытия или свёртки карточка собрана заново — фокус на её новую кнопку раскрытия (sel), а не в body
  function focusIn(card, sel) { const b = card && card.isConnected ? card.querySelector(sel) : null; if (b) try { b.focus({ preventScroll: true }); } catch (e) { /* узел ушёл */ } }
  // «2 уровня · 3 выхода · 10 устройств» — по черновику (как было «Выходов: N · устройств: M»)
  const groupMeta = (g) => [K.tn("ep.tiersN", g.tiers.length), K.tn("ep.exitsN", countExits(g)), K.tn("ep.devicesN", devicesIn(g))].join(" · ");
  // у российской — «ключи» и кто её выбрал: «1 уровень · 2 ключа · 2 устройства · выбрали: 2 пользователя»
  const ruMeta = (g, noWho) => { const w = ruWho(g.id); return [K.tn("ep.tiersN", g.tiers.length), K.tn("ep.ru.keysN", countExits(g)), K.tn("ep.devicesN", devicesIn(g)),
    !noWho && w.known && (w.u || w.d) ? t("ep.ru.whoMeta", { w: ruWhoText(w) }) : ""].filter(Boolean).join(" · "); };
  // имя группы — окном (Kit.renameDialog): строка перерисовывается живыми данными, правка на месте пропадала бы
  function renameGroup(gid) {
    const g = groupOf(gid) || (forms[gid] ? forms[gid].draft : null);
    if (!g) return;
    Kit.renameDialog({ title: t("ep.groupName"), value: g.name || "", display: groupLabel(gid), empty: gid === "main", aria: t("ep.groupName"),
      reset: gid === "main" ? { label: t("ep.groupNameDefault") } : null,          // RN §4.1: запись "" — имя по умолчанию
      save: (v, dup) => K.API.groups.rename(gid, { name: v, allow_duplicate: dup || undefined }).then((r) => { reread(); return r; }, (e) => { if (Kit.errKind(e) === "gone") { reread(); throw new Error(t("kit.goneElse")); } throw e; }) });
  }
  function groupCard(gid) {
    const f = forms[gid];
    const card = el("section", { class: "gx-card kk-eg-card", "data-find": "exits.group." + gid, "aria-label": groupLabel(gid) });
    f.card = card;
    renderCard(gid);
    return card;
  }
  function renderCard(gid) {
    const f = forms[gid], g = f.draft, card = f.card, p = pol();
    if (!card) return;
    const isOpen = open[gid] === true;
    // российская группа (решение 10 — только в «Российских группах»; РФ-группы Ш1, владелец 28.10 «как у выходов») —
    // та же карточка: шапка со значком роутера, «сейчас: …» по её ключам, в теле — те же блоки и её факты (ruFacts)
    const ru = (g.role || "abroad") === "ru";
    const chips = [];
    if (p && p.policy.new_exits_group === gid) chips.push(U.chip(t("ep.defaultGroup"), "accent"));
    if (p && p.policy.tg_proxy_group === gid) chips.push(U.chip(t("ep.tgProxy"), "default"));
    const bodyId = "eg-b-" + gid;
    const shown = isOpen;
    card.classList.toggle("kk-eg-card--ru", ru);
    const head = foldHead({ key: "egh:" + gid, icon: "pool", lead: ru ? K.domMark(18, "kk-eg-head__ic kk-eg-head__ic--rf") : null,
      title: groupLabel(gid), open: isOpen, controls: bodyId, after: chips, meta: ru ? ruMeta(g) : groupMeta(g),
      state: [ru ? ruNowChip(f.base, ruNow(f.base)) : nowLine(f.base)], menu: groupMenu(gid), onToggle: () => { open[gid] = !isOpen; renderCard(gid); focusIn(card, ".kk-eg-tog"); } });
    card.classList.toggle("is-open", shown && !f.gone);
    const kids = [head];
    // группу с правками удалили в другом месте: карточка остаётся с «Уже удалено в другом месте» до «Закрыть» (REV-s1-t8-a П-4)
    if (f.gone) kids.push(el("div", { class: "kk-eg-body" }, U.al("danger", t("kit.goneElse"), "", { btns: [U.btn(t("kit.close"), "tertiary", () => { delete forms[gid]; renderAll(); })] })));
    if (!f.sb) f.sb = Kit.saveBar({ count: () => Kit.dirtyKeys(f.base, f.draft, KEYS).length, valid: () => validGroup(f.draft),
      // ответ прогона с rev ≠ base_rev — перекладка (SE §7): перечитать и сравнить объект формы
      onDry: () => K.API.policy.put(policyBody(gid), true).then((res) => { if (res && res.rev !== undefined && res.rev !== null && res.rev !== f.rev) K.loadAll(["policy", "exits"]).then(() => { syncForms(); renderCard(gid); }); return res; }),
      // строки, известные заранее, — по черновику на момент прогона (не на момент сборки полосы)
      impact: (res) => impact([freqChanged(f) ? t("ep.xrayRestart") : "", f.draft.fail === "direct" && f.base.fail !== "direct" ? t("ep.warn.fail_direct") : ""].concat(ordImpact(f)).filter(Boolean))(res),
      onSave: () => withConsent((b) => K.API.policy.put(b), policyBody(gid)),
      onCancel: () => { f.draft = copy(f.base); f.list = []; renderCard(gid); },
      onSaved: (res, how) => { if (how === "ok") { f.base = copy(f.draft); f.list = []; refreshButtons(); K.toast(t("ep.saved", { g: groupLabel(gid) }), "", "success"); } reread().then(() => { syncForms(); renderAll(); }); },
      onConflict: () => K.loadAll(["policy", "exits"]).then(() => { const r = rebase(gid, groupOf(gid), readRev()); renderCard(gid); return { mode: r.mode, listText: f.listText }; }),
      list: () => f.list.map((ed) => ({ text: t("ep.editLine", { what: tk("ep.key.", ed.key.replace(".", "_")) }), apply: () => { f.draft = Kit.applyAgain(f.draft, ed); f.list = f.list.filter((x) => x !== ed); edited(gid); } })) });
    // тело — на всю ширину под шапкой: первый уровень (что делать без выходов, набор, уровни, условия), второй —
    // «Поведение и проверки», удаление и полоса «Сохранить»; свёрнутая — пустое скрытое тело (цель aria-controls)
    kids.push(shown && !f.gone ? el("div", { class: "kk-eg-body", id: bodyId }, failRow(gid), presetBlock(gid), ru ? null : layoutBlock(gid), tiersBlock(gid), ru ? ruFacts(gid) : null, rulesBlock(gid), moreBlock(gid), f.sb.el)
      : f.gone ? null : el("div", { class: "kk-eg-body", id: bodyId, hidden: true }));
    card.replaceChildren(...kids.filter(Boolean));
    if (f.list.length) f.sb.setList(f.listText); else f.sb.refresh();
    refreshButtons();
    card.querySelectorAll(".ko-blk").forEach(koFit);
  }
  // таблица уровней (владелец 14.11, styles.css ko-blk): «Выход» — шириной самого длинного имени таблицы и типа под ним
  // (--ko-nw), «Нода» — самой широкой ячейки, не шире 18rem (--ko-dw); подписи шапки — не уже своих слов. Ширины —
  // текста одной строкой (ko-fit на время замера), а не колонок. Заново — после шрифтов, когда блок стал видим или сменил
  // ширину (ResizeObserver) и когда адрес ноды показали или скрыли (режим стрима); замер — в следующем кадре: он меняет
  // ширину блока («ResizeObserver loop» в обратном вызове).
  // Узкая часть и телефон (шапки колонок нет) — не мерим. Строка с «было: …» под именем — без типа (не прыгает при правке)
  // Review 3.3.7.23: «Выход» is at most 30rem — one 100-character name does not stretch the column, it wraps to the
  // second line, whole in the title. The measure and the new widths go without transitions (ko-still until the style
  // flush): under «reduce motion» the global rule (1 ms, property all) made a max-width / grid-template-columns
  // transition of every row on every redraw. Cards are built detached — measured again once inserted (renderAll,
  // renderRuCards); one node-address observer per block
  let koRo = null;
  const KO_NW_MAX = 30;                                  // rem
  function koFit(box) {
    const fit = () => {
      const ch = box.isConnected ? box.querySelector(":scope > .ko-ch") : null;
      if (!ch || !ch.getClientRects().length) return;
      const tw = (e) => { if (!e || !e.getClientRects().length) return 0; const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect().width; };
      const bw = (e) => (e && e.getClientRects().length ? e.getBoundingClientRect().width : 0);
      box.classList.add("ko-fit", "ko-still");
      let nw = tw(ch.children[1]), dw = tw(ch.children[2]);
      box.querySelectorAll(".kk-eg-exit").forEach((r) => {
        const n = r.querySelector(":scope > .kk-eg-exit__n");
        const dirty = r.classList.contains("is-dirty");   // точка правки перед именем (b::before, 6 + 6 px) — в Range не входит
        if (n) nw = Math.max(nw, tw(n.querySelector(":scope > b")) + (dirty ? 12 : 0), dirty ? 0 : tw(n.querySelector(":scope > .gx-desc")));
        dw = Math.max(dw, bw(r.querySelector(":scope > .ko-node")));
      });
      box.classList.remove("ko-fit");
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      const v = [Math.ceil(Math.min(nw, KO_NW_MAX * rem) + 1) + "px", Math.ceil(Math.min(dw, 18 * rem) + 1) + "px"];
      if (box.style.getPropertyValue("--ko-nw") !== v[0]) box.style.setProperty("--ko-nw", v[0]);
      if (box.style.getPropertyValue("--ko-dw") !== v[1]) box.style.setProperty("--ko-dw", v[1]);
      void box.offsetWidth;                              // style flush with the new widths, still without transitions
      box.classList.remove("ko-still");
    };
    let raf = 0;
    const later = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; fit(); }); };
    fit();
    if (typeof ResizeObserver === "function") {
      if (!koRo) koRo = new ResizeObserver((es) => es.forEach((e) => { const b = e.target;
        if (!b.isConnected) koRo.unobserve(b); else if (b.__koLater) b.__koLater(); }));
      box.__koLater = later;
      koRo.observe(box);
    }
    // режим стрима: адрес ноды показали «глазом» (или он скрылся сам) — ячейка другой ширины, колонка — по ней
    if (typeof MutationObserver === "function") {
      if (box.__koMo) box.__koMo.disconnect();
      box.__koMo = new MutationObserver(later);
      box.__koMo.observe(box, { subtree: true, attributes: true, attributeFilter: ["data-sec-shown"] });
    }
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit);
  }
  // правка формы, после которой карточка собирается заново: прежний «что изменится» устарел
  const edited = (gid) => { layoutTouch(gid); renderCard(gid); const f = forms[gid]; if (f && f.sb && !f.list.length) f.sb.update(); };
  const changed = (gid) => { const f = forms[gid]; if (f && f.sb) f.sb.update(); refreshButtons(); };
  const freqChanged = (f) => !same(f.base.checks.freq, f.draft.checks.freq);
  // «Свой интервал» — 10–600 с (policy._validate); поле этого числа — во втором уровне группы
  const freqValid = (g) => { const fr = g.checks && g.checks.freq; return !(fr && fr.mode === "custom" && !(fr.every_s >= 10 && fr.every_s <= 600)); };
  // «Куда встают новые»: last | first | id уровня группы (policy._validate ep.err.new_tier)
  const newTierValid = (g) => { const nt = g.new_exits_tier || "last"; return nt === "last" || nt === "first" || g.tiers.some((tr) => tr.id === nt); };
  function validGroup(g) {
    if (!freqValid(g)) return false;
    if (!newTierValid(g)) return false;
    if (g.return_to_primary && g.return_to_primary.enabled && !(g.return_to_primary.hold_min >= 1 && g.return_to_primary.hold_min <= 120)) return false;
    if ((g.rules || []).some((r) => Object.keys(ruleErrors(r, g)).length)) return false;
    if (Object.keys(groupRuleErrors(g)).length) return false;
    return true;
  }
  // «Свой»: правка поля пресета превращает набор в «Свой» (§1.3)
  function touchPreset(g) { if (g.preset !== "custom" && g.preset !== "compat") g.preset = "custom"; else if (g.preset === "compat") g.preset = "custom"; }

  function failRow(gid) {
    const g = forms[gid].draft;
    const warn = el("div", { class: "gx-hint kk-eg-warn", text: g.fail === "direct" ? t("ep.failDirectWarn") : "" });
    // строка про адреса сайтов (Р-Г9): одной строкой + «Подробнее» — полный текст (UX-аудит 20.10: абзац ~400 знаков)
    const dns = el("div", { class: "kk-eg-dns", "data-eg-dns": gid });
    const drawDns = (focus) => {
      const full = dnsLine(gid, g), id = "eg-dns-" + gid;
      dns.hidden = !full;
      if (!full) { dns.replaceChildren(); return; }
      const on = !!DNS_OPEN[gid];
      const more = U.btn(t(on ? "ep.collapse" : "kit.more"), "link", () => { DNS_OPEN[gid] = !on; drawDns(true); });
      more.setAttribute("aria-expanded", String(on)); more.setAttribute("aria-controls", id);
      dns.replaceChildren(el("div", { class: "kk-eg-dns__l" }, el("span", { class: "gx-hint", text: dnsShort(gid) }), more),
        el("div", { class: "gx-hint", id, hidden: !on, text: full }));
      if (focus) try { more.focus({ preventScroll: true }); } catch (e) { /* узел ушёл */ }
    };
    const sel = U.select([{ v: "block", l: t("ep.failBlock") }, { v: "direct", l: t("ep.failDirect") }], g.fail, (v) => { g.fail = v; warn.textContent = v === "direct" ? t("ep.failDirectWarn") : ""; drawDns(); changed(gid); }, { aria: t("ep.failLabel") });
    drawDns();
    return el("div", { class: "kk-eg-row" }, el("span", { class: "kk-eg-l", text: t("ep.failLabel") }), sel, warn, dns);
  }
  // Р-Г9 (SPEC-stage1-exit-groups §5): адреса сайтов узел узнаёт через «Основную» (один DNS на всех, gw-all); она лежит
  // и её последний шаг — блок — gw-all берёт лучший выход следующей зарубежной группы (assign.gw_all), и только когда
  // недоступны и они — DNS молчит. 3.3.7.25 (B1-a, вариант В): имена списков «напрямую» тем, чей российский трафик
  // идёт с узла (gw_rd, gw_rx 0x201), отвечает свой dnsmasq kaskad-gw-dnsru — напрямую с узла; остальным и всем
  // xray-устройствам — как было; xray-устройствам российской группы с прокси-выходом имя разрешает роутер (§4.4).
  // Строка — у «Основной» (по её черновику) и у российской группы (по сохранённой «Основной»)
  function dnsLine(gid, g) {
    if (gid === "main") return g.fail === "block" ? t("ep.dnsMainBlock") : "";
    if ((g.role || "abroad") !== "ru") return "";
    const m = groupOf("main");
    return m && m.fail === "block" ? t("ep.dnsRuGroup", { g: groupLabel("main") }) : "";
  }
  // та же мысль одной строкой (полный текст — по «Подробнее»): у «Основной» — про неё, у российской — про «Основную»
  const dnsShort = (gid) => (gid === "main" ? t("ep.dnsMainShort") : t("ep.dnsRuShort", { g: groupLabel("main") }));
  // Ф17: поля встроенных наборов внутренней группы (policy.preset_fields(p, "ru")) — для немедленного применения в черновике
  const RU_PRESET_FIELDS = {
    standard: {
      flap_standby: true, evict_degraded: true, return_to_primary: { enabled: true, hold_min: 10 },
      night_rebalance: { enabled: false, at: "04:00" }, drop_on_degrade: false,
      rules: [{ id: "r-loss", name: "", enabled: true, exits: "all",
        when: { match: "all", conds: [{ metric: "loss", op: ">", value: 30, unit: "pct", min_fails: 3 }], hold: { minutes: 2 } },
        then: "degraded", back: { match: "all", conds: [{ metric: "loss", op: "<", value: 10, unit: "pct" }], hold: { minutes: 5 }, manual: false }, push: true }],
      checks: { freq: { mode: "often", every_s: null }, speed: { enabled: false }, services: [], geo: { enabled: true, every_h: 24, confirm: 2, action: "push", expect: "RU" } },
    },
    eco: {
      flap_standby: true, evict_degraded: true, return_to_primary: { enabled: true, hold_min: 10 },
      night_rebalance: { enabled: false, at: "04:00" }, drop_on_degrade: false, rules: [],
      checks: { freq: { mode: "normal", every_s: null }, pace: "eco", speed: { enabled: false }, services: [], geo: { enabled: true, every_h: 24, confirm: 2, action: "push", expect: "RU" } },
    },
    strict: {
      flap_standby: true, evict_degraded: true, return_to_primary: { enabled: true, hold_min: 10 },
      night_rebalance: { enabled: false, at: "04:00" }, drop_on_degrade: false,
      rules: [
        { id: "r-rtt", name: "", enabled: true, exits: "all", when: { match: "all", conds: [{ metric: "rtt", op: ">", value: 1.5, unit: "x_norm" }], hold: { minutes: 3 } },
          then: "degraded", back: { match: "all", conds: [{ metric: "rtt", op: "<", value: 1.2, unit: "x_norm" }], hold: { minutes: 5 }, manual: false }, push: true },
        { id: "r-loss", name: "", enabled: true, exits: "all", when: { match: "all", conds: [{ metric: "loss", op: ">", value: 10, unit: "pct", min_fails: 2 }], hold: { minutes: 2 } },
          then: "degraded", back: { match: "all", conds: [{ metric: "loss", op: "<", value: 5, unit: "pct" }], hold: { minutes: 5 }, manual: false }, push: true },
        { id: "r-loss-hard", name: "", enabled: true, exits: "all", when: { match: "all", conds: [{ metric: "loss", op: ">", value: 50, unit: "pct", min_fails: 3 }], hold: { minutes: 1 } },
          then: "remove", back: { match: "all", conds: [{ metric: "loss", op: "<", value: 10, unit: "pct" }], hold: { minutes: 5 }, manual: false }, push: true },
      ],
      checks: { freq: { mode: "often", every_s: null }, speed: { enabled: false }, services: [], geo: { enabled: true, every_h: 24, confirm: 2, action: "push", expect: "RU" } },
    },
  };
  const ruPresetKey = (g) => {
    const pr = g && g.preset;
    if (pr === "ru_home" || pr === "standard") return "standard";
    if (pr === "eco" || pr === "economy") return "eco";
    if (pr === "strict") return "strict";
    return "custom";
  };
  function presetBlock(gid) {
    const f = forms[gid], g = f.draft, p = pol(), ru = (g.role || "abroad") === "ru";
    const fc = p && p.forecast && p.forecast.probe_mb_day ? p.forecast.probe_mb_day[gid] : null;
    const pick = (v) => {
      if (ru) {
        const src = v === "standard" ? ((p && p.presets && p.presets.ru && p.presets.ru.ru_home) || RU_PRESET_FIELDS.standard) : RU_PRESET_FIELDS[v];
        if (src) applyPreset(g, src);
        if (v === "eco") g.checks.pace = "eco";
        else if ((v === "standard" || v === "strict") && g.checks && g.checks.pace === "eco") g.checks.pace = "smart";
        g.preset = v === "standard" ? "ru_home" : v;
        edited(gid);
        return;
      }
      const src = p && p.presets && p.presets.abroad ? p.presets.abroad[v] : null;
      if (src) applyPreset(g, src);
      g.preset = v;
      edited(gid);
    };
    const curVal = () => (ru ? ruPresetKey(g) : g.preset);
    const items = (ru ? RU_PRESETS : PRESETS).map((v) => {
      const title = ru && v !== "custom" ? t("ep.presetRu." + v) : t("ep.preset." + v);
      const desc = ru && v !== "custom" ? t("ep.presetRuD." + v) : t("ep.presetD." + v);
      return { v, title, desc, note: v === curVal() && fc !== null && fc !== undefined ? t("ep.probeDay", { n: K.fmtInt(fc) }) : "", dis: v === "custom" && curVal() !== "custom" };
    });
    const list = radioLive(items, curVal, pick, { aria: t("ep.presetLabel") });
    list.classList.add("kk-eg-presets");
    if (ru) return el("div", { class: "kk-eg-blk" }, sub(t("ep.presetLabel"), t("ep.presetTextRu")), list);
    const compat = el("div", { class: "kk-eg-compat" + (g.preset === "compat" ? " is-on" : "") },
      el("div", { class: "kk-eg-compat__t" }, el("b", { text: t("ep.preset.compat") }), el("span", { class: "gx-desc", text: t("ep.presetD.compat") })),
      g.preset === "compat" ? stdBtn(gid, "tertiary") : U.btn(t("ep.compatPick"), "ghost", () => pick("compat")));
    return el("div", { class: "kk-eg-blk" }, sub(t("ep.presetLabel"), t("ep.presetText")), list, compat);
  }
  function applyPreset(g, src) {
    PRESET_KEYS.forEach((k) => { if (src[k] !== undefined) g[k] = copy(src[k]); });
    const c = src.checks || src;
    if (c.freq) g.checks.freq = copy(c.freq);
    if (c.services) g.checks.services = copy(c.services);
    if (c.geo) g.checks.geo = copy(c.geo);
    if (c.speed && c.speed.enabled !== undefined) g.checks.speed.enabled = !!c.speed.enabled;
  }

  // ── «Расстановка выходов» (3.3.7.21, BRIEF-GROUP-LAYOUTS; владелец 12.11 «поставил предустановку и ничего не
  // настраивал»): шаблоны уровней группы. Карточки — те же, что у набора поведения (U.radio, kk-eg-presets): встроенные,
  // затем свои, текущий отмечен, последней — «Свой шаблон». Нажатие — окно с предпросмотром сервера (POST …/layout
  // {dry}: уровни с выходами, что останется вне уровней, сколько устройств переедет) и «Применить» / «Отмена»; запись —
  // сразу, своим запросом (как «Включить «Стандарт»»), пока у группы несохранённые правки — карточки неактивны. Сервер
  // — единственный, кто расставляет (gw/layouts.py): панель только показывает его прогон. Правка уровней вручную
  // снимает шаблон в черновике (layoutTouch) и на сервере при «Сохранить» (policy_ops._keep_layouts) — «Своя
  // расстановка»; строка под карточками говорит это. У российской группы шаблонов нет (каждый ключ — свой уровень).
  const LAY_CLASSES = ["awg31", "awg20", "awg_old", "wg", "vless_tls", "vless_reality", "vless", "other"];
  const LAY_FAMS = ["any", "v6", "v4"];
  const LAY_SCOPES = ["all", "first", "each"];
  const LAY_MAX_RULES = 10;                                // layouts.MAX_RULES
  const layShape = (g) => JSON.stringify(((g && g.tiers) || []).map((tr) => [tr.id, (tr.exits || []).slice().sort()]));
  // черновик: уровни как в сохранённой группе — её шаблон; изменены (выход перенесён, уровень добавлен, убран, сдвинут)
  // — шаблона нет (вернули как было — снова есть)
  function layoutTouch(gid) {
    const f = forms[gid];
    if (!f || !f.base || !f.base.layout) return;
    f.draft.layout = layShape(f.draft) === layShape(f.base) ? copy(f.base.layout) : null;
  }
  // правило словами: своё имя или «IPv6 · AWG 3.1»; «каждая нода» / «первая нода» — после
  function layRuleText(r) {
    const cls = (r.classes || []).filter((c) => LAY_CLASSES.indexOf(c) >= 0);
    const parts = [];
    if (r.family === "v6" || r.family === "v4") parts.push(t("ep.lay.fam." + r.family));
    if (cls.length && cls.length < LAY_CLASSES.length) parts.push(cls.map((c) => t("ep.lay.cls." + c)).join(", "));
    let s = (r.name || "").trim() || (parts.length ? parts.join(" · ") : t("ep.lay.allExits"));
    if (r.scope === "first" || r.scope === "each") s += " (" + t("ep.lay.scope." + r.scope) + ")";
    return r.skip ? t("ep.lay.skipped", { what: s }) : s;
  }
  // схема уровней карточки одной строкой: «IPv6: AWG 3.1 → 2.0 → VLESS · затем IPv4», «IPv4: … · IPv6 — вне уровней»,
  // «Все выходы — один уровень», «Нода 1 → нода 2 → …»; соседние куски с той же цепочкой — «затем IPv4».
  // compact — строка карточки блока (две строки, у 1280 — 114 px): версии AWG одним «AWG», одинаковые цепочки двух
  // семей — «IPv6 → IPv4: AWG → VLESS», семья вне уровней — «без IPv6»; полная схема — в подсказке карточки
  const LAY_SHORT = { awg31: ["AWG", "3.1"], awg20: ["AWG", "2.0"], awg_old: ["AWG", "1.x"], wg: ["", "WireGuard"],
    vless_tls: ["VLESS", "TLS"], vless_reality: ["VLESS", "Reality"], vless: ["", "VLESS"], other: ["", ""] };
  function laySchema(rules, short) {
    const compact = short === true;                     // не индекс .map(laySchema)
    const rs = (rules || []).filter((r) => r && typeof r === "object");
    const famOf = (r) => (r.family === "v6" || r.family === "v4" ? r.family : "");
    const skip = rs.filter((r) => r.skip), live = rs.filter((r) => !r.skip);
    if (live.length === 1 && !famOf(live[0]) && !(live[0].classes || []).length && !skip.length)
      return live[0].scope === "each" ? t("ep.lay.sch.each") : live[0].scope === "first" ? t("ep.lay.sch.first") : t("ep.lay.sch.one");
    const segs = [];
    live.forEach((r) => {
      const fam = famOf(r);
      let seg = segs[segs.length - 1];
      if (!seg || seg.fam !== fam) { seg = { fam, toks: [], last: "" }; segs.push(seg); }
      const cls = (r.classes || []).filter((c) => LAY_SHORT[c]);
      let tok = cls.map((c) => {
        const [fm, v] = LAY_SHORT[c];
        if (c === "other") return t("ep.lay.cls.other");
        if (compact && fm && /^\d/.test(v)) { seg.last = fm; return fm; }       // «AWG 3.1», «2.0» → «AWG»
        const s = fm && fm !== seg.last ? fm + " " + v : v;
        seg.last = fm || v;
        return s;
      }).filter((s, i, a) => !compact || a.indexOf(s) === i).join(" + ");
      if (!tok) tok = fam ? "" : t("ep.lay.allExits");
      if (r.scope === "each") tok = (tok ? tok + " " : "") + "(" + t("ep.lay.scope.each") + ")";
      else if (r.scope === "first") tok = (tok ? tok + " " : "") + "(" + t("ep.lay.scope.first") + ")";
      if (tok && !(compact && seg.toks[seg.toks.length - 1] === tok)) seg.toks.push(tok);
    });
    const famName = (f) => t("ep.lay.fam." + f);
    const parts = [];
    let plain = [];                                        // куски без протоколов («IPv6 → IPv4») — одной цепочкой
    segs.forEach((s, i) => {
      if (s.fam && !s.toks.length) { plain.push(famName(s.fam)); return; }
      if (plain.length) { parts.push(plain.join(" → ")); plain = []; }
      const prev = segs[i - 1], last = parts[parts.length - 1];
      const same = prev && s.fam && prev.fam && prev.toks.join("|") === s.toks.join("|");
      if (same && compact && last && last.fams) last.fams.push(famName(s.fam));
      else if (same) parts.push(t("ep.lay.sch.then", { fam: famName(s.fam) }));
      else parts.push({ fams: s.fam ? [famName(s.fam)] : [], toks: s.toks });
    });
    if (plain.length) parts.push(plain.join(" → "));
    const meth = live.length && live.every((r) => (r.method || "best_rtt") === (live[0].method || "best_rtt")) ? live[0].method || "best_rtt" : "";
    if (meth && meth !== "best_rtt") parts.push(tk("ep.method.", meth).toLowerCase());
    skip.forEach((r) => parts.push(t(compact ? "ep.lay.sch.outS" : "ep.lay.sch.out", { what: famOf(r) ? famName(famOf(r)) : layRuleText(Object.assign({}, r, { skip: false })) })));
    return parts.map((p) => (typeof p === "string" ? p : (p.fams.length ? p.fams.join(" → ") + ": " : "") + p.toks.join(" → "))).join(" · ");
  }
  function layoutsAll() {
    const p = pol();
    const own = ((p && p.policy && p.policy.layouts) || []).map((x) => ({ id: x.id, name: x.name, desc: K.tn("ep.lay.ownD", (x.rules || []).length), rules: x.rules, own: true }));
    return ((p && p.layouts_builtin) || []).map((x) => Object.assign({}, x)).concat(own);
  }
  const layName = (lid) => { const x = layoutsAll().find((y) => y.id === lid); return x ? x.name : String(lid || ""); };
  // Н-131 (круг 16): «Вернуть как было» после «Применить» — не только 5 с в тосте, но и строкой блока «Расстановка
  // выходов», пока уровни и шаблон группы те же, что сразу после «Применить» (любая их смена — правка, новые выходы по
  // шаблону, другая вкладка — строку снимает), и пока страница открыта: прежние уровни знает только эта вкладка (сервер
  // их не хранит). Н-132: нажали — сразу «Возвращаю…» (тост и кнопка заняты), итог — тостом после записи
  const LAY_UNDO = Object.create(null);                  // gid -> {before, name, after: вид групп после «Применить» | null, busy}
  const LAY_STALE = new Set();                            // Н-134: «gid|lid» — свой шаблон изменён после «Применить» (эта вкладка)
  // REV-R16 C: вид — настройки уровней (имя, способ, веса, допуски, выходы; что именно — Н-141 ниже) и шаблон: сервер оставляет
  // шаблон при переименовании уровня или смене способа (policy_ops._keep_layouts), а «Вернуть как было» вернуло бы
  // прежние и молча стёрло правку — любая правка уровней строку снимает
  // Н-141 (круг 17): вид — только то, что правит человек или что меняет расстановку: порядок уровней (id), имя, способ,
  // «по порядку (вручную)», допуски, веса, выходы уровня набором (их порядок — только у уровня «вручную»: у остальных его
  // ведёт сервер, v6 первыми) и шаблон; подпись (label) и прочие поля сервера строку не снимают
  const LAY_KEYS = ["id", "name", "method", "tolerance_ms", "tolerance_pct"];
  const layNow = (g) => JSON.stringify([((g && g.tiers) || []).map((tr) => {
    const ex = (tr.exits || []).slice(), w = tr.weights || {}, man = tr.order === "manual";
    return LAY_KEYS.map((k) => (tr[k] === undefined ? null : tr[k])).concat([man, man ? ex : ex.sort(), Object.keys(w).sort().map((e) => [e, w[e]])]);
  }), (g && g.layout && g.layout.id) || null]);
  // Н-141: вид «после» — с данных, где эта запись уже есть (rev ответа «Применить»): перечитывание не удалось (loadQuiet
  // молчит) — в данных прежние уровни, и следующее чтение сняло бы строку без всякой правки; тогда вид — при первом
  // чтении с этой rev (другая rev — строки нет, тост её заменял)
  const layRev = (u) => u.rev !== undefined && u.rev !== null;
  function laySnap(gid, u) { if (u.after === null && !u.busy && (!layRev(u) || readRev() === u.rev)) u.after = layNow(groupOf(gid)); }
  function layUndoOf(gid) {
    const u = LAY_UNDO[gid];
    if (!u) return null;
    if (layRev(u)) laySnap(gid, u);
    if (u.after !== null && !u.busy && layNow(groupOf(gid)) !== u.after) { delete LAY_UNDO[gid]; return null; }
    return u.after === null && !u.busy ? null : u;        // запись ещё не перечитана — строки нет (тост её заменяет)
  }
  // строка под карточками: что будет с новыми выходами; после «Применить» — в ней же «Вернуть как было» (REV-R16 E: одна
  // строка о шаблоне, а не две подряд)
  function layNote(gid, note, dis) {
    const u = layUndoOf(gid);
    if (!u) return el("p", { class: "gx-hint", "data-eg-lay-note": gid, text: note });
    const b = U.btn(t(u.busy ? "ep.lay.undoing" : "ep.lay.undo"), "link", () => layoutUndo(gid, u.before));
    b.disabled = !!u.busy || dis;
    if (u.busy) b.setAttribute("aria-busy", "true");
    b.setAttribute("data-eg-lay-undo-btn", gid);
    return el("p", { class: "gx-hint", "data-eg-lay-note": gid, "data-eg-lay-undo": gid }, el("span", { text: note + " " }), b);
  }
  // Блок плотный, как «Набор настроек» рядом (владелец: плотные списки, подробности по нажатию; REV-GROUP-LAYOUTS
  // N4): карточка — имя и схема уровней строкой; описание — в подсказке карточки и в окне предпросмотра. «Свой
  // шаблон» — не выбор, а действие: кнопка в строке заголовка (как «Разложить заново» у «Уровней»), что она делает —
  // в её подсказке. Под карточками — одна строка о текущем шаблоне и, если есть, заметки сервера: шаблон не нашёл
  // выходов для уровней (S1, fallback) или уровней уже 10 и новые выходы добавлены в последний (capped)
  function layoutBlock(gid) {
    // layout {id: null, out} — своя расстановка, где выходы, не поставленные прежним шаблоном, остаются вне уровней
    const f = forms[gid], lay = f.base.layout || null, cur = (lay && lay.id) || null, why = unsavedWhy(gid), p = pol();
    const max = (p && p.layouts_max) || 12, nOwn = layoutsAll().filter((x) => x.own).length;
    const items = layoutsAll().map((x) => ({ title: x.name, note: laySchema(x.rules, true), sch: laySchema(x.rules), on: x.id === cur, dis: !!why, tip: [x.desc, laySchema(x.rules)].filter(Boolean).join("\n"),
      // одна фишка: «Сейчас» у текущего, иначе «Рекомендуем» / «свой» (две фишки в узкой карточке — две лишние строки)
      chips: [x.id === cur ? U.chip(t("ep.lay.now"), "success") : x.recommended ? U.chip(t("ep.lay.rec"), "accent") : x.own ? U.chip(t("ep.lay.own"), "default") : null].filter(Boolean),
      pick: () => layoutPreview(gid, x.id) }));
    const list = U.radio(items, { aria: t("ep.lay.title") });
    list.classList.add("kk-eg-presets");
    list.setAttribute("data-eg-lay", gid);
    // подсказки: у карточки — описание и схема; у имени — его полный текст, у краткой схемы — полная
    Array.from(list.children || []).forEach((b, i) => {
      if (!items[i] || !b.querySelector) return;
      b.title = items[i].tip;
      const nm = b.querySelector(".gx-radio__t > span"), sc = b.querySelector(".gx-radio__n");
      if (nm) nm.title = items[i].title;
      if (sc) sc.title = items[i].sch;
    });
    const full = nOwn >= max;
    const addBtn = U.btn(t("ep.lay.add"), "tertiary", () => layoutEditor(gid, null), { icon: "plus", tip: full ? t("ep.lay.addMax", { n: max }) : t("ep.lay.addD") });
    addBtn.disabled = !!why || full;
    addBtn.setAttribute("data-eg-lay-add", gid);
    // одна строка под карточками: что будет с новыми выходами и что сделает правка уровней
    const nOut = ((lay && lay.out) || []).length;
    const note = cur && !(f.draft.layout && f.draft.layout.id) ? t("ep.lay.willClear", { name: layName(cur) })
      : cur ? t("ep.lay.cur", { name: layName(cur) }) : nOut ? t("ep.lay.ownOut", { n: nOut }) : t("ep.lay.ownArr");
    const warns = cur ? [lay.fallback ? t("ep.lay.fallbackNow") : "", lay.capped ? t("ep.lay.cappedNow", { max: MAX_TIERS }) : ""].filter(Boolean) : [];
    // Н-133 (круг 16): шаблон оставил выходы вне уровней («Только IPv4» — IPv6) — строкой и у группы, не только в
    // предпросмотре (при fallback они стоят на «Остальных» — об этом строка выше)
    const outNow = cur && nOut && !lay.fallback ? t("ep.lay.outNow", { list: layNames(lay.out) }) : "";
    // Н-134: свой шаблон изменили в этой вкладке после «Применить» — уровни группы по прежней версии
    const stale = cur && LAY_STALE.has(gid + "|" + cur) ? t("ep.lay.stale", { name: layName(cur) }) : "";
    return el("div", { class: "kk-eg-blk" }, el("div", { class: "kk-rg-h" }, sub(t("ep.lay.title"), t("ep.lay.text")), addBtn), list,
      layNote(gid, note, !!why), outNow ? el("p", { class: "gx-hint", "data-eg-lay-out": gid, text: outNow }) : null,
      stale ? el("p", { class: "gx-hint kk-eg-warn", "data-eg-lay-stale": gid, text: stale }) : null,
      full ? el("p", { class: "gx-hint", text: t("ep.lay.addMax", { n: max }) }) : null,
      warns.map((w) => el("p", { class: "gx-hint kk-eg-warn", role: "status", "data-eg-lay-warn": gid, text: w })),
      why ? el("p", { class: "gx-hint", text: why }) : null);
  }
  // фишка выхода: длинное имя — многоточием, целиком — в подсказке
  const layChip = (id, tone) => { const c = U.chip("", tone); c.replaceChildren(el("span", { class: "kk-lay__nm", text: exitTag(id) })); c.title = exitTag(id); return c; };
  const layNames = (ids) => ids.slice(0, 3).map(exitTag).join(", ") + (ids.length > 3 ? " " + t("ep.lay.andMore", { n: ids.length - 3 }) : "");
  // предпросмотр простыми словами: «Что изменится» (уровней было → станет, кто переедет, что останется вне уровней,
  // подсказки: нет IPv6, выходы с доменом считаются IPv4, лишние уровни слиты) и что НЕ меняется; затем уровни сервера
  // (имя, способ, выходы фишками). Пустая группа и один выход — свои строки. ``was`` — уровней с выходами у группы
  // сейчас. S1 (fallback): ни один выход не подошёл к уровням шаблона — те, что он оставляет вне уровней, стоят на
  // «Остальные» (иначе группа осталась бы без выходов) — строка-предупреждение. N1: «по соединениям» у «Основной» —
  // закреплённых устройств нет, вместо числа переездов — строка об этом (per_conn)
  function layPreviewBody(res, was) {
    const lv = (res.levels || []).filter((x) => (x.exits || []).length), outIds = res.out || [];
    const total = lv.reduce((a, x) => a + x.exits.length, 0) + outIds.length;
    const dv = res.devices || {}, n = Number(dv.moved) || 0;
    const items = [];
    if (!total) items.push(["", "circle-info", t("ep.lay.empty")]);
    else {
      items.push(["", "layers", t("ep.lay.chgLevels", { a: was, b: lv.length })]);
      if (res.fallback) items.push(["warn", "triangle-exclamation", t("ep.lay.fallback", { list: layNames(lv[0] ? lv[0].exits : []) })]);
      items.push(dv.per_conn ? ["", "persons", t("ep.lay.perConn")] : [n ? "warn" : "", "persons", n ? K.tn("ep.lay.moveN", n) : t("ep.lay.moveNone")]);
      if (outIds.length) items.push(["warn", "eye-slash", t("ep.lay.outLine", { list: layNames(outIds) })]);
      if (total === 1) items.push(["", "circle-info", t("ep.lay.one")]);
    }
    if (res.no_v6 && total) items.push(["", "circle-info", t("ep.lay.noV6")]);     // пустой группе хватает строки «выходов нет»
    if (res.named && total) items.push(["", "circle-info", t("ep.lay.named", { n: res.named })]);
    if (res.merged) items.push(["warn", "triangle-exclamation", t("ep.lay.merged", { n: res.merged, max: MAX_TIERS })]);
    items.push(["", "lock", t("ep.lay.keep")]);
    const chg = el("aside", { class: "gx-chg kk-lay__chg", "aria-label": t("ps.chg") }, el("div", { class: "gx-chg__h" }, K.icon("list-check", 16), el("span", { text: t("ps.chg") })),
      el("ul", { class: "gx-impact" }, items.map((x) => el("li", { class: "gx-impact__i" + (x[0] ? " gx-impact__i--" + x[0] : "") },
        el("span", { class: "gx-impact__m" }, K.icon(x[1], 14)), el("span", { text: x[2] })))));
    chg.setAttribute("data-lay-moved", dv.per_conn ? "conn" : String(n));
    if (res.fallback) chg.setAttribute("data-lay-fallback", "");
    const out = [chg];
    if (lv.length) out.push(el("ol", { class: "kk-lay__lv", "aria-label": t("ep.lay.levels") }, lv.map((x, i) => el("li", { class: "kk-lay__l" },
      el("div", { class: "kk-lay__h" }, el("b", { text: x.name ? t("ep.tierHead", { n: i + 1, name: x.name }) : t("ep.tierN", { n: i + 1 }) }),
        el("span", { class: "gx-desc", text: tk("ep.method.", x.method) + " · " + K.tn("ep.exitsN", x.exits.length) })),
      el("div", { class: "kk-lay__ex" }, x.exits.map((id) => layChip(id, "default")))))));
    return out;
  }
  function layoutPreview(gid, lid) {
    if (unsavedWhy(gid)) return null;
    const x = layoutsAll().find((y) => y.id === lid);
    if (!x) return null;
    const body = el("div", { class: "kk-lay", "data-lay-prev": lid, "aria-live": "polite" },
      el("div", { class: "kk-rg__wait", role: "status" }, el("span", { class: "gx-spin gx-spin--sm", "aria-hidden": "true" }), t("ep.lay.wait")));
    const d = K.openDialog({ icon: "layers", size: "md", title: t("ep.lay.prevT", { name: x.name }), sub: groupLabel(gid),
      blocks: [U.p(x.desc || ""), el("p", { class: "gx-hint kk-lay__sch", text: laySchema(x.rules) }), body] });
    const g0 = forms[gid] ? forms[gid].base : groupOf(gid);
    const was = ((g0 && g0.tiers) || []).filter((tr) => (tr.exits || []).length).length;
    const st = { rev: null, busy: false };
    const go = U.btn(t("ep.lay.apply"), "primary", () => run(), { md: true });
    go.dataset.layGo = lid;
    go.disabled = true;
    const own = x.own ? [U.btn(t("ep.lay.edit"), "ghost", () => { d.close(); layoutEditor(gid, x); }, { md: true, icon: "pencil" }),
      U.btn(t("ep.lay.del"), "ghost", () => layoutDelete(gid, x, d), { md: true, icon: "trash-bin" })] : [];
    d.setFoot(own.concat([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), go]));
    const fail = (e) => body.replaceChildren(U.al("danger", t("ep.lay.err"), (e && e.message) || "", { btns: [U.btn(t("kit.retry"), "tertiary", load)] }));
    function load() {
      go.disabled = true;
      return K.API.groups.layout(gid, { layout: lid, dry: true }).then((res) => {
        st.rev = res && res.rev !== undefined ? res.rev : readRev();
        body.replaceChildren(...layPreviewBody(res || {}, was));
        go.disabled = false;
      }, fail);
    }
    function run() {
      if (st.busy || go.disabled) return null;
      st.busy = true; go.disabled = true; go.setAttribute("aria-busy", "true");
      const before = { tiers: copy((g0 && g0.tiers) || []), layout: copy((g0 && g0.layout) || null) };
      return K.API.groups.layout(gid, { layout: lid, rev: st.rev }).then((res) => {
        d.close();
        // Н-131: и строкой блока, пока уровни и шаблон группы — те, что сразу после этой записи (вид — после перечитывания
        // с этой записью, Н-141)
        const u = { before, name: x.name, after: null, busy: false, rev: res && res.rev !== undefined ? res.rev : null };
        LAY_UNDO[gid] = u;
        LAY_STALE.delete(gid + "|" + lid);
        Promise.resolve(reread()).then(() => { if (LAY_UNDO[gid] === u) laySnap(gid, u); syncForms(); renderAll(); });
        // «Вернуть как было» — в этом тосте (пока он виден): прежние уровни и прежний шаблон (layoutUndo)
        K.toast(t("ep.lay.done", { name: x.name, g: groupLabel(gid) }), "", "success", { act: { label: t("ep.lay.undo"), on: () => layoutUndo(gid, before) } });
      }, (e) => {
        st.busy = false; go.removeAttribute("aria-busy");
        // данные устарели (409) — прогон заново с новыми, иначе — ошибка строкой и «Применить» снова доступна
        if (e && e.status === 409 && e.code === "policy_changed") { Promise.resolve(reread()).then(load); return; }
        go.disabled = false;
        K.toast((e && e.message) || t("kit.failed"), "", "danger");
      });
    }
    load();
    return d;
  }
  // «Вернуть как было» после «Применить»: был шаблон — он применяется снова (тот же расчёт сервера), и, если выходы с тех
  // пор не менялись (те же уровни), возвращаются и настройки уровней (имена, способы, веса) — запись формы, шаблон
  // остаётся (policy_ops._keep_layouts: уровни те же); выходы поменялись — шаблон вернулся, уровни расставлены заново
  // (тост говорит это). Была своя расстановка — прежние уровни записью формы (шаблон снимается сервером; выходы, что
  // новый шаблон оставил вне уровней и что были в уровнях, возвращаются в уровни). Были у неё выходы вне уровней
  // ({id: null, out}), а новый шаблон их поставил, — форма шлёт этот же layout: сервер снова убирает их из уровней
  // (REV-GROUP-LAYOUTS N2, policy_ops._keep_layouts). Выходы группы с тех пор поменялись (сервер: use_move или
  // layout.out) — вернуть нельзя: своя строка, а не общее «не удалось»
  function layoutUndo(gid, before) {
    const tid = before.layout && before.layout.id;
    const shapeOf = (tiers) => layShape({ tiers });
    // Н-132: ответ сразу — «Возвращаю…» тостом и занятая кнопка строки (запись — шаблон, перечитывание и уровни — идёт
    // секунды); второе нажатие, пока идёт первое, — ничего
    const u = LAY_UNDO[gid] && LAY_UNDO[gid].before === before ? LAY_UNDO[gid] : null;
    if (u && u.busy) return Promise.resolve(null);
    // REV-R17 N1, N3: из тоста — как у кнопки строки: несохранённые правки группы — сначала их (запись прежних имён rev
    // не меняет, и «Сохранить» вернул бы имена шаблона); «Вернуть» не этого «Применить» (строку уже сняли: ушли со
    // страницы, другое «Применить») или уровни с тех пор изменили — отказ тостом, а не молча стёртая правка
    const why = unsavedWhy(gid);
    const stale = !u || (u.after !== null && layNow(groupOf(gid)) !== u.after);
    if (why || stale) {
      if (!why && u) delete LAY_UNDO[gid];
      K.toast(why || t("ep.lay.undoStale", { g: groupLabel(gid) }), "", "warning");
      if (u) renderAll();
      return Promise.resolve(null);
    }
    u.busy = true; renderAll();
    K.toast(t("ep.lay.undoing"), "", "info");
    const end = (keep) => { if (u && LAY_UNDO[gid] === u) { if (keep) u.busy = false; else delete LAY_UNDO[gid]; } };
    const step = tid ? K.API.groups.layout(gid, { layout: tid, rev: readRev() }).then(() => reread()) : Promise.resolve();
    let sent = null;                                     // группа, как её записали (Н-142)
    return step.then(() => {
      const p = pol(), g = p && (p.policy.groups || []).find((y) => y.id === gid);
      if (!g) throw new Error(t("ep.lay.undoGone"));
      if (tid && shapeOf(g.tiers) !== shapeOf(before.tiers)) return "relaid";
      const doc = copy(p.policy);
      doc.groups = doc.groups.map((y) => {
        const c = stripLabels(copy(y));
        if (y.id !== gid) return c;
        c.tiers = stripLabels({ tiers: copy(before.tiers) }).tiers;
        if (!tid) c.layout = before.layout && (before.layout.out || []).length ? { id: null, custom: false, out: copy(before.layout.out) } : null;
        sent = c;
        return c;
      });
      return withConsent((b) => K.API.policy.put(b), { policy: doc, rev: p.rev }).then(() => "ok");
    }).then((how) => {
      end(false);
      Promise.resolve(reread()).then(() => { if (how === "ok") layFormSync(gid, sent); syncForms(); renderAll(); });
      K.toast(how === "ok" ? t("ep.lay.undone", { g: groupLabel(gid) }) : t("ep.lay.undoRelaid", { name: layName(tid) }), "", how === "ok" ? "success" : "warning");
    }, (e) => {
      const moved = !!e && (e.code === "use_move" || (e.code === "field" && /\.layout\.out$/.test(String((e.data || {}).field || ""))));
      end(!moved);                                       // не удалось по другой причине — строка остаётся: можно ещё раз
      Promise.resolve(reread()).then(() => { syncForms(); renderAll(); });
      if (moved) K.toast(t("ep.lay.undoMoved", { g: groupLabel(gid) }), "", "warning");
      else K.toast(t("ep.lay.undoFail"), (e && e.message) || "", "danger");
    });
  }
  // Н-142 (круг 17): имена уровней — вне rev сервера (gw/rev.py), а повтор шаблона в «Вернуть как было» уже переложил
  // форму на его имена: запись прежних имён rev не меняет, syncForms форму с той же rev не трогает — на экране и в
  // следующем «Сохранить» остались имена шаблона. Форма без правок берёт записанное: свежие данные, если запись в них
  // уже есть (rev формы сброшен — syncForms перекладывает её на них), иначе (перечитывание не удалось) — записанные уровни
  function layFormSync(gid, sent) {
    const f = forms[gid];
    if (!f || f.gone || !sent || dirtyOf(gid)) return;
    if (layNow(groupOf(gid)) === layNow(sent)) { f.rev = null; return; }
    [f.base, f.draft].forEach((x) => { x.tiers = copy(sent.tiers); x.layout = copy(sent.layout); });
  }
  // удалить свой шаблон: подтверждение в окне; группы с ним — «Своя расстановка», их уровни остаются
  function layoutDelete(gid, x, d) {
    const used = ((pol() && pol().policy.groups) || []).filter((g) => g.layout && g.layout.id === x.id).map((g) => g.label || groupLabel(g.id));
    const q = K.openDialog({ stack: true, tone: "danger", icon: "trash-bin", title: t("ep.lay.delT", { name: x.name }),
      blocks: [U.p(used.length ? t("ep.lay.delUsed", { list: used.join(", ") }) : t("ep.lay.delText"))] });
    q.setFoot([U.btn(t("c.cancel"), "tertiary", () => q.close(), { md: true }), U.btn(t("ep.lay.del"), "danger", () => {
      K.API.layouts.del(x.id).then(() => { q.close(); if (d) d.close(); reread(); K.toast(t("ep.lay.deleted", { name: x.name }), "", "success"); },
        (e) => K.toast((e && e.message) || t("kit.failed"), "", "danger"));
    }, { md: true })]);
    return q;
  }
  // «Свой шаблон»: имя и правила уровней (добавить, убрать, сдвинуть; у правила — семейство адреса, протоколы фишками,
  // ноды, способ выбора или «не ставить в уровни»). За основу — шаблон группы, если он есть (его правила как есть; своя
  // расстановка без шаблона правилами не описывается — тогда одно правило «все выходы»). Сохранить — свой шаблон
  // сервера (проверка там же); после — его предпросмотр в этой группе.
  // Плотно (владелец: плотные списки, раскрытие по нажатию; REV-GROUP-LAYOUTS N4): правило — строка-сводка
  // «1 · IPv6 · AWG 3.1 · Лучший отклик» со стрелками и корзиной; нажатие (Enter / пробел — это кнопка) раскрывает его
  // настройки на месте, фокус остаётся на строке. Новое правило («Добавить уровень») — сразу раскрыто, как и
  // единственное правило пустого редактора. Правка шаблона, по которому стоят группы, их уровни не двигает — строка
  // говорит: перестроятся после «Применить» в группе
  const LAY_ED = { seq: 0 };                              // номер окна: id настроек правила (aria-controls)
  // Н-135 (круг 16): поле имени с пределом (names.MAX — 40 знаков) — счётчик «n из 40» под полем, как у «Переименовать»
  // (Kit.rename): U.input срезает лишнее, счётчик говорит, что предел достигнут (не молча на полуслове)
  function nameField(label, inp, max, o) {
    const f = U.field(label, inp, Object.assign({ hint: "" }, o || {})), h = f._hint;
    if (!h) return f;
    // диктор — только у предела (последние 5 знаков): счётчик на каждый знак он повторял бы (REV-R16 E)
    const say = el("span", { class: "gx-vh", "aria-live": "polite" });
    f.append(say);
    const n = () => {
      const k = Array.from(inp.value).length, s = t("kit.nameCount", { n: k, max });
      h.textContent = s;
      say.textContent = k >= max - 5 ? s : "";
    };
    inp.addEventListener("input", n);
    n();
    return f;
  }
  function layoutEditor(gid, x) {
    const g = forms[gid] ? forms[gid].base : groupOf(gid);
    const base = x || (g && g.layout ? layoutsAll().find((y) => y.id === g.layout.id) : null);
    const ed = { name: x ? x.name : base ? t("ep.lay.copyName", { name: base.name }) : "", rules: copy((base && base.rules) || [{ name: "", family: "any", classes: [], scope: "all", method: "best_rtt", skip: false }]), err: "" };
    const nameIn = U.input({ value: ed.name, max: 40, aria: t("ep.lay.name"), ph: t("ep.lay.namePh"), onInput: (v) => { ed.name = v; sync(); } });
    const list = el("div", { class: "kk-lay__rules", "data-lay-rules": "" });
    const errBox = el("div", { class: "kk-lay__err" });
    // схема уровней по правилам — как в карточке, обновляется на каждую правку
    const sch = el("p", { class: "gx-hint kk-lay__sch", "aria-live": "polite", "data-lay-sch": "" });
    const names = [];                                       // поле имени каждого правила: подсказка — правило словами
    const sums = [];                                        // строка-сводка каждого правила (sync обновляет)
    const OPEN = new Set();                                 // раскрытые правила (сами объекты ed.rules: ↑ ↓ их не теряют)
    if (!base) ed.rules.forEach((r) => OPEN.add(r));
    const seq = ++LAY_ED.seq;
    const ruleSum = (r, i) => (i + 1) + " · " + layRuleText(r) + (r.skip ? "" : " · " + tk("ep.method.", r.method || "best_rtt"));
    const addBtn = U.btn(t("ep.lay.addRule"), "tertiary", () => { if (ed.rules.length >= LAY_MAX_RULES) return; const r = { name: "", family: "any", classes: [], scope: "all", method: "best_rtt", skip: false };
      ed.rules.push(r); OPEN.add(r);
      draw(["[data-lay-rule='" + (ed.rules.length - 1) + "'] input", "[data-lay-add]"]); }, { icon: "plus" });
    const used = x ? ((pol() && pol().policy.groups) || []).filter((y) => y.layout && y.layout.id === x.id).map((y) => y.label || groupLabel(y.id)) : [];
    const d = K.openDialog({ icon: "sliders", size: "md", title: x ? t("ep.lay.editT", { name: x.name }) : t("ep.lay.addT"),
      blocks: [nameField(t("ep.lay.name"), nameIn, 40), el("p", { class: "gx-hint", text: t("ep.lay.rulesD") }),
        used.length ? el("p", { class: "gx-hint", "data-lay-used": "", text: t("ep.lay.editUsed", { list: used.join(", ") }) }) : null,
        sch, list, el("div", { class: "kk-eg-acts" }, addBtn), errBox].filter(Boolean) });
    const save = U.btn(t("c.save"), "primary", () => send(), { md: true });
    save.dataset.laySave = "";
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), save]);
    function sync() {
      save.disabled = !ed.name.trim() || !ed.rules.length;
      addBtn.disabled = ed.rules.length >= LAY_MAX_RULES;
      sch.textContent = t("ep.lay.schIs", { s: laySchema(ed.rules) });
      names.forEach((n, i) => { if (n && ed.rules[i]) n.placeholder = layRuleText(Object.assign({}, ed.rules[i], { name: "", skip: false })); });
      sums.forEach((n, i) => { if (n && ed.rules[i]) n.title = n.textContent = ruleSum(ed.rules[i], i); });
    }
    function ruleRow(r, i) {
      const sel = (items, v, set, aria) => U.select(items, v, (nv) => { set(nv); sync(); }, { aria });
      const fam = sel(LAY_FAMS.map((v) => ({ v, l: t("ep.lay.famL." + v) })), r.family || "any", (v) => { r.family = v; }, t("ep.lay.famA", { n: i + 1 }));
      const how = sel(["best_rtt", "even", "weights", "capacity", "skip"].map((v) => ({ v, l: v === "skip" ? t("ep.lay.skip") : t("ep.method." + v) })),
        r.skip ? "skip" : r.method || "best_rtt", (v) => { if (v === "skip") r.skip = true; else { r.skip = false; r.method = v; } }, t("ep.lay.howA", { n: i + 1 }));
      const scope = sel(LAY_SCOPES.map((v) => ({ v, l: t("ep.lay.scopeL." + v) })), r.scope || "all", (v) => { r.scope = v; }, t("ep.lay.scopeA", { n: i + 1 }));
      const chips = el("div", { class: "gx-quick", role: "group", "aria-label": t("ep.lay.clsA", { n: i + 1 }) }, LAY_CLASSES.map((c) => {
        const on = (r.classes || []).indexOf(c) >= 0;
        const b = el("button", { type: "button", "aria-pressed": String(on), text: t("ep.lay.cls." + c) });
        b.addEventListener("click", () => { r.classes = on ? r.classes.filter((y) => y !== c) : (r.classes || []).concat([c]); draw("[data-lay-c='" + i + ":" + c + "']"); });
        b.setAttribute("data-lay-c", i + ":" + c);
        return b;
      }));
      const nm = U.input({ value: r.name || "", max: 40, aria: t("ep.lay.ruleNameA", { n: i + 1 }), ph: layRuleText(Object.assign({}, r, { name: "", skip: false })), onInput: (v) => { r.name = v; sync(); } });
      names[i] = nm;
      // ↑ ↓ и «убрать» перерисовывают список — фокус остаётся на той же кнопке у правила на его новом месте
      const mv = (dir) => { const j = i + dir; if (j < 0 || j >= ed.rules.length) return; const tmp = ed.rules[i]; ed.rules[i] = ed.rules[j]; ed.rules[j] = tmp;
        draw(["[data-lay-mv='" + j + ":" + dir + "']", "[data-lay-mv='" + j + ":" + -dir + "']"]); };
      const up = U.btn("", "ghost", () => mv(-1), { icon: "arrow-up-from-line", tip: t("ep.up"), aria: t("ep.lay.upA", { n: i + 1 }) });
      const dn = U.btn("", "ghost", () => mv(1), { icon: "arrow-down-to-line", tip: t("ep.down"), aria: t("ep.lay.downA", { n: i + 1 }) });
      const rm = U.btn("", "ghost", () => { ed.rules.splice(i, 1); draw(["[data-lay-rm='" + Math.min(i, ed.rules.length - 1) + "']", "[data-lay-add]"]); }, { icon: "trash-bin", tip: t("ep.lay.rmRule"), aria: t("ep.lay.rmA", { n: i + 1 }) });
      up.setAttribute("data-lay-mv", i + ":-1"); dn.setAttribute("data-lay-mv", i + ":1"); rm.setAttribute("data-lay-rm", String(i));
      up.disabled = i === 0; dn.disabled = i === ed.rules.length - 1; rm.disabled = ed.rules.length < 2;
      // строка-сводка — кнопка раскрытия (Enter / пробел); настройки — под ней, скрыты, пока правило свёрнуто
      const open = OPEN.has(r), bodyId = "lay-rule-" + seq + "-" + i;
      const sumTx = el("span", { class: "kk-lay__sum", text: ruleSum(r, i), title: ruleSum(r, i) });
      sums[i] = sumTx;
      const tog = el("button", { type: "button", class: "kk-lay__tog", "aria-expanded": String(open), "aria-controls": bodyId, "data-lay-tog": String(i) }, K.icon("chevron-down", 16), sumTx);
      const body = el("div", { class: "kk-lay__rb", id: bodyId, hidden: !open },
        nameField(t("ep.lay.ruleName"), nm, 40, { opt: t("ep.lay.opt") }),
        el("div", { class: "gx-fields__grid gx-fields__grid--2" }, U.field(t("ep.lay.fam"), fam), U.field(t("ep.lay.scope"), scope)),
        el("div", { class: "kk-lay__cls" }, el("span", { class: "gx-field__l", text: t("ep.lay.cls") }), chips,
          el("span", { class: "gx-hint", text: (r.classes || []).length ? "" : t("ep.lay.clsAny") })),
        U.field(t("ep.lay.how"), how));
      const row = el("div", { class: "kk-lay__rule" + (open ? " is-open" : ""), "data-lay-rule": String(i) },
        el("div", { class: "kk-lay__h" }, tog, el("span", { class: "kk-lay__btns" }, up, dn, rm)), body);
      tog.addEventListener("click", () => {
        const on = !OPEN.has(r);
        if (on) OPEN.add(r); else OPEN.delete(r);
        tog.setAttribute("aria-expanded", String(on));
        body.hidden = !on;
        row.classList.toggle("is-open", on);
      });
      return row;
    }
    function draw(focusSel) {
      names.length = 0;
      sums.length = 0;
      list.replaceChildren(...ed.rules.map(ruleRow));
      errBox.replaceChildren(...(ed.err ? [U.al("danger", t("ep.lay.saveErr"), ed.err, { row: true })] : []));
      sync();
      const box = d.el || list;
      for (const s of [].concat(focusSel || [])) {
        const n = (s === "[data-lay-add]" ? addBtn : box.querySelector ? box.querySelector(s) : null);
        if (n && !n.disabled) { try { n.focus({ preventScroll: true }); } catch (e) { /* узел ушёл */ } break; }
      }
    }
    function send() {
      if (save.disabled) return null;
      save.disabled = true;
      const body = { name: ed.name.trim(), rules: ed.rules.map((r) => ({ name: (r.name || "").trim(), family: r.family || "any", classes: (r.classes || []).slice(), scope: r.scope || "all", method: r.method || "best_rtt", skip: !!r.skip })) };
      const call = x ? K.API.layouts.edit(x.id, body) : K.API.layouts.add(body);
      // Н-134 (круг 16): правила изменились — у групп с этим шаблоном уровни по прежней версии (строка у группы до
      // «Применить» в ней; знает эта вкладка — сервер версию применённого шаблона не хранит)
      const rk = (rs) => JSON.stringify((rs || []).map((r) => [(r.name || "").trim(), r.family || "any", (r.classes || []).slice().sort(), r.scope || "all", r.method || "best_rtt", !!r.skip]));
      const users = x && rk(x.rules) !== rk(body.rules) ? ((pol() && pol().policy.groups) || []).filter((y) => y.layout && y.layout.id === x.id).map((y) => y.id) : [];
      return call.then((res) => {
        users.forEach((g) => LAY_STALE.add(g + "|" + x.id));
        d.close();
        const lid = (res && res.id) || (x && x.id);
        Promise.resolve(reread()).then(() => { if (lid && !unsavedWhy(gid) && forms[gid]) layoutPreview(gid, lid); });
        K.toast(t("ep.lay.saved", { name: body.name }), "", "success");
      }, (e) => { ed.err = (e && e.message) || t("kit.failed"); draw(); });
    }
    draw();
    return { d, ed, draw, send };
  }

  // Уровни: упорядоченный список «в форме» (↑ ↓ и выбор уровня; без перетаскивания на 390 px)
  // Способы выбора уровня: у российской группы «По скорости» — только при замере скорости группы (без замера он как
  // «Поровну», assign._capacity_w); уже сохранённый «По скорости» остаётся в списке как есть (РФ-группы 29.10)
  const methodsOf = (g, tr) => METHODS.filter((m) => m !== "capacity" || (g.role || "abroad") !== "ru" || tr.method === "capacity" || !!(g.checks && g.checks.speed && g.checks.speed.enabled));
  // смена способа или новый выход в уровне двигает только новые устройства: уже закреплённые остаются, пока их выход
  // работает (assign: «stays: never moves inside a tier»), и переходят при ночной перекладке (REV-plan С-1, вариант а)
  // «По соединениям» у «Основной» — закреплений нет: ядро выбирает выход каждому соединению сразу (assign per_conn) —
  // подсказка про уже подключённые там неверна (REV-3312 П-1)
  function laterHint(gid, tr) {
    const f = forms[gid], g = f.draft, bt = (f.base.tiers || []).find((x) => x.id === tr.id);
    if (gid === "main" && g.per_connection) return null;
    if (tr.exits.length < 2 || (bt && bt.method === tr.method && (bt.order || "auto") === (tr.order || "auto") && tr.exits.every((id) => bt.exits.indexOf(id) >= 0))) return null;
    const nr = g.night_rebalance || {};
    return el("p", { class: "gx-hint kk-eg-later", role: "status", text: nr.enabled ? t("ep.laterNight", { at: nr.at || "04:00" }) : t("ep.laterNoNight") });
  }
  // ── Порядок в уровне (PLAN-order Ш5): ряды «силы» с сервера (live.groups.<gid>.ranks — assign.rows, тот же расчёт,
  // что выбор), ручной порядок (order: "manual"), перетаскивание и стрелки одним ходом (Kit.orderMove) ──────────────
  // режим уровня для хода: «по соединениям» у «Основной» — locked (порядок не действует), ручной — free, иначе ranked
  const perConn = (gid, g) => gid === "main" && !!g.per_connection;
  const tierMode = (gid, g, tr) => (perConn(gid, g) ? "locked" : tr.order === "manual" ? "free" : "ranked");
  const sameSet = (a, b) => (a || []).length === (b || []).length && (a || []).every((x) => (b || []).indexOf(x) >= 0);
  const ORD_SHOWN = Object.create(null);                 // «gid:tid» -> {ids, r}: порядок автоуровня и ряды, показанные последними
  const ORD_FREE = Object.create(null);                  // «gid:tid» -> true: «показать» — следующий показ по свежим рядам
  // способ уровня -> чем ядро меряет ряды (assign._ranked, поле by); «Лучший отклик» — мс или отклик к своей норме
  const BY_OF = { best_rtt: ["rtt", "x_norm"], least_conn: ["least_conn"], weights: ["weights"], capacity: ["capacity"], even: ["even"] };
  // ряды сервера посчитаны для такого уровня: тот же флаг порядка и способ. После «Сохранить» база уже новая, а ряды —
  // до следующего круга сборщика старые (REV-order З-1). Участников нет — ядро отдаёт «even» при любом способе
  function groupUsesHttp(g) {
    if ((g.checks?.targets || g.role) === "ru") return false;
    return (g.tiers || []).some((tier) => (tier.exits || []).some((id) => {
      const r = rowOf(id);
      return r && r.enabled !== false && ["ok", "degraded", "standby"].includes(r.pstate) &&
        (r.udpTransport || r.kind === "awg" || r.wg || r.proto === "hysteria2");
    }));
  }
  function ranksFit(gid, g, tr, r) {
    const pc = perConn(gid, g), man = !pc && tr.order === "manual";
    if ((r.order || "auto") !== (man ? "manual" : "auto")) return false;
    if (!r.rows.length) return true;
    if (["rtt", "x_norm"].includes(r.by)) {
      const http = groupUsesHttp(g);
      if (r.rtt_kind !== (http ? "http" : "tcp") && tr.exits.some((id) => rowOf(id)?.tcpMs !== undefined)) return false;
      // A source change or expired sample invalidates the previous queue before the next live update.
      if (r.rtt_kind && r.rows.some((row) => Array.isArray(row) &&
          row.some((x) => x && Number.isFinite(x.v) && rowOf(x.id)?.[http ? "httpRankMs" : "rttMs"] === null))) return false;
    }
    return (pc ? ["per_connection"] : man ? ["manual"] : BY_OF[tr.method] || ["even"]).indexOf(r.by) >= 0;
  }
  // ряды уровня: ok — свежие и уровень не правили; changed — правили, пока не сохранено, или ряды ещё от прежнего
  // способа; none — сборщик молчит или рядов нет.
  // 3.3.7.16 (решение владельца 03.11 «до «Сохранить» — сразу вид нового способа»): правили автоуровень — ряды по данным
  // строк (previewRanks, pv: true; «пересчитаются после сохранения» остаётся строкой). Список держит фокус или поднятую
  // строку (ordHeld), а у сервера ряды уже другие — ряды и порядок того показа (held, upd: «Порядок обновился ·
  // показать»): метки Р1 → Р2 → Р3 всегда идут по порядку строк (владелец 03.11: Р1 оказался внизу — порядок держался,
  // а метки брались из свежих рядов)
  function rankOf(gid, tr) {
    const f = forms[gid], lg = K.liveMark ? K.liveMark("groups") : null, lv = lg && lg[gid];
    const r = lv && lv.ranks && lv.ranks[tr.id];
    if (!r || !Array.isArray(r.rows)) return { st: "none", r: null };
    const bt = ((f && f.base.tiers) || []).find((x) => x.id === tr.id);
    const keep = (x) => [x.method, x.order || "auto", x.tolerance_ms, x.tolerance_pct, JSON.stringify(x.weights || {})];
    const same = !!bt && sameSet(bt.exits, tr.exits) && JSON.stringify(keep(bt)) === JSON.stringify(keep(tr)) && !!f.base.per_connection === !!f.draft.per_connection;
    if (same && ranksFit(gid, f.draft, tr, r)) return heldRank(gid, tr, r);
    if (tierMode(gid, f.draft, tr) === "ranked") return { st: "ok", r: previewRanks(tr, f.draft), pv: true };
    return { st: "changed", r };
  }
  function heldRank(gid, tr, r) {
    const key = gid + ":" + tr.id, was = ORD_SHOWN[key];
    if (was && was.r.rtt_kind === r.rtt_kind && was.r.nodata === r.nodata && !ORD_FREE[key] && ordHeld(gid) && sameSet(was.ids, tr.exits) && was.ids.join("\n") !== rankIds(r, tr).join("\n")) return { st: "ok", r: was.r, held: true, upd: true };
    ORD_FREE[key] = false;
    ORD_SHOWN[key] = { ids: rankIds(r, tr), r };
    return { st: "ok", r };
  }
  // «показать» у «Порядок обновился»: ряды — свежие, строки переезжают (как фоновое обновление)
  function ordShowNew(gid, tr) {
    ORD_FREE[gid + ":" + tr.id] = true;
    const f = forms[gid], play = f && f.card ? flipPrep(f.card) : null;
    renderCard(gid);
    if (play) play();
    focusIn(f && f.card, '[data-ord-sec="' + CSS.escape(tr.id) + '"] [data-ord-row]');
  }
  // кто «не участвует» (out сервера): снят сторожем (не отвечает, условие, квота — сам), ждёт первой проверки (ещё не
  // проверен или нет замера), снят вручную или выключен — по строке выхода; так и идут: снятые, ждущие, остальные
  function outKind(x) {
    if (x.why === "unknown" || x.why === "nometric") return "first";
    const r = rowOf(x.id);
    if (!r || r.enabled === false || r.manual || r.manualWhy) return "own";
    return "taken";
  }
  const OUT_ORDER = ["taken", "first", "own"];
  const outSorted = (r) => { const o = (r && r.out) || []; return [].concat(...OUT_ORDER.map((k) => o.filter((x) => outKind(x) === k))); };
  // строки автоуровня по рядам: ряды по порядку (Р1 → Р2 → …), затем «не участвуют»; чего в рядах нет — в конце
  function rankIds(r, tr) {
    const ids = [].concat(...r.rows.map((row) => row.map((x) => x.id)), outSorted(r).map((x) => x.id))
      .filter((id, i, a) => tr.exits.indexOf(id) >= 0 && a.indexOf(id) === i);
    tr.exits.forEach((id) => { if (ids.indexOf(id) < 0) ids.push(id); });
    return ids;
  }
  // ряды автоуровня по данным строк — вид способа до «Сохранить» (решение владельца 03.11), по правилам assign._ranked
  // ядра: «Лучший отклик» — по общей для группы метрике, если замеры есть у всех кандидатов, «По скорости» — приём последнего теста, без замера — среднее (wait), замеров
  // нет — поровну (nodata). Сервер посчитает свои ряды после «Сохранить»
  function previewRanks(tr, group) {
    const ids = tr.exits.slice(), pos = (id) => ids.indexOf(id);
    const st = (id) => { const r = rowOf(id); return !r || r.enabled === false ? "off" : r.pstate || "unknown"; };
    const cls = ["ok", "degraded", "standby"].find((k) => ids.some((id) => st(id) === k)) || null;
    const cands = cls ? ids.filter((id) => st(id) === cls) : [];
    const res = { by: "even", queue: false, order: "auto", klass: cls, nodata: false, rows: [], out: ids.filter((id) => cands.indexOf(id) < 0).map((id) => ({ id, why: st(id) })) };
    if (!cands.length) return res;
    const even = (list) => list.map((id) => ({ id, v: null, share: 1 / list.length }));
    const pct = (tr.tolerance_pct === undefined ? 20 : Number(tr.tolerance_pct) || 0) / 100;
    const rowsBy = (v, desc, tol, subset = cands) => {
      let rest = subset.filter((id) => v[id] !== undefined).sort((a, b) => (desc ? v[b] - v[a] : v[a] - v[b]) || pos(a) - pos(b));
      const out = [];
      while (rest.length) {
        const lead = v[rest[0]], row = rest.filter((id, i) => !i || (desc ? v[id] >= lead * (1 - pct) : v[id] <= lead + tol(lead)));
        rest = rest.filter((id) => row.indexOf(id) < 0);
        out.push(row.sort((a, b) => pos(a) - pos(b)));
      }
      return out;
    };
    if (tr.method === "best_rtt") {
      const v = {}, http = groupUsesHttp(group || { tiers: [tr] });
      cands.forEach((id) => {
        const r = rowOf(id), ms = r && (http ? r.httpRankMs : r.rttMs);
        if (Number.isFinite(ms) && ms > 0) v[id] = ms;
      });
      Object.assign(res, { by: "rtt", rtt_kind: http ? "http" : "tcp", queue: true });
      if (Object.keys(v).length !== cands.length) return Object.assign(res, { nodata: true, rows: [even(cands)] });
      const tolMs0 = Number(tr.tolerance_ms === undefined ? 30 : tr.tolerance_ms) || 0;
      // As in assign._ranked, place a route with at least 10 pp more failed probes behind the others.
      const loss = (id) => rowOf(id).rankLossPct, known = cands.map(loss).filter(Number.isFinite);
      const worse = (id) => Number.isFinite(loss(id)) && loss(id) >= Math.min(...known) + 10;
      const rank = (subset) => rowsBy(v, false, (best) => Math.max(tolMs0, best * pct), subset);
      const ranked = rank(cands.filter((id) => !worse(id))).concat(rank(cands.filter(worse)));
      res.rows = ranked.map((row, i) => row.map((id) => ({ id, v: v[id], share: i ? 0 : 1 / row.length })));
      return res;
    }
    if (tr.method === "least_conn") {
      const v = {};
      cands.forEach((id) => { const r = rowOf(id); v[id] = r && typeof r.devices === "number" ? r.devices : 0; });
      Object.assign(res, { by: "least_conn", queue: true });
      res.rows = rowsBy(v, false, () => 0).map((row, i) => row.map((id) => ({ id, v: v[id], share: i ? 0 : 1 / row.length })));
      return res;
    }
    if (tr.method === "weights") {
      const w = {};
      cands.forEach((id) => { const x = Number((tr.weights || {})[id]); w[id] = x > 0 ? x : 1; });
      const tot = cands.reduce((a, id) => a + w[id], 0);
      res.by = "weights";
      res.rows = cands.map((id) => w[id]).filter((x, i, a) => a.indexOf(x) === i).sort((a, b) => b - a)
        .map((wv) => cands.filter((id) => w[id] === wv).map((id) => ({ id, v: wv, share: wv / tot })));
      return res;
    }
    if (tr.method === "capacity") {
      const cw = {};
      cands.forEach((id) => { const r = rowOf(id); if (r && r.speed && typeof r.speed.mbps === "number" && r.speed.mbps > 0) cw[id] = r.speed.mbps; });
      const got = Object.keys(cw);
      res.by = "capacity";
      if (!got.length) return Object.assign(res, { nodata: true, rows: [even(cands)] });
      const mean = got.reduce((a, id) => a + cw[id], 0) / got.length, wOf = (id) => (cw[id] !== undefined ? cw[id] : mean);
      const tot = cands.reduce((a, id) => a + wOf(id), 0), w = {};
      cands.forEach((id) => { w[id] = wOf(id); });
      // без замера — на месте среднего: в ряду измеренных рядом с ним, а не хвостом (как assign._ranked сервера)
      res.rows = rowsBy(w, true).map((row) => row.map((id) => (cw[id] !== undefined ? { id, v: cw[id], share: w[id] / tot } : { id, v: null, share: w[id] / tot, wait: true })));
      return res;
    }
    res.rows = [even(cands)];
    return res;
  }
  // список уровня держит фокус или поднятую строку: строки не переставляются по свежим рядам (PLAN-order §2.2)
  const ordHeld = (gid) => {
    if (Kit.orderLifted && Kit.orderLifted("eg:" + gid)) return true;
    const ae = typeof document !== "undefined" ? document.activeElement : null;
    return !!(ae && ae.closest && ae.closest('[data-ord-root="eg:' + gid + '"]'));
  };
  // порядок строк уровня на экране: ручной — список; автоуровень со свежими рядами — ряды, затем «не участвуют»; иначе —
  // сохранённый список. Ход начинается с этого порядка: ручной порядок — тот, что человек видел
  function shownOrder(gid, g, tr) {
    const rk = rankOf(gid, tr);
    if (tierMode(gid, g, tr) !== "ranked" || rk.st !== "ok") return tr.exits.slice();
    return rankIds(rk.r, tr);
  }
  function ordModel(gid) {
    const g = forms[gid].draft;
    return { steps: (g.role || "abroad") === "ru", sections: g.tiers.map((tr) => ({ id: tr.id, mode: tierMode(gid, g, tr), items: shownOrder(gid, g, tr) })) };
  }
  const ordOpts = (gid) => ({ max: MAX_TIERS, newId: () => newTierId(forms[gid].draft) });
  // ход в черновик: уровни в порядке модели, их выходы — как в модели; ставший ручным — order: "manual"; опустевший шаг
  // внутренней группы уходит (выбранный в «Куда встают новые» — снова «на последний»)
  function ordApply(gid, res) {
    const g = forms[gid].draft, by = Object.create(null);
    g.tiers.forEach((tr) => { by[tr.id] = tr; });
    g.tiers = res.model.sections.map((s) => {
      const tr = by[s.id] || { id: s.id, name: "", exits: [], method: "even", weights: {}, tolerance_ms: 30, tolerance_pct: 20 };
      tr.exits = s.items.slice();
      if (res.manual.indexOf(s.id) >= 0) tr.order = "manual";
      return tr;
    });
    res.dropped.forEach((id) => { if (g.new_exits_tier === id) g.new_exits_tier = "last"; });
  }
  function ordMove(gid, from, to, how) {
    const res = Kit.orderMove(ordModel(gid), from, to, ordOpts(gid));
    if (!res.ok) return false;
    const play = Kit.orderFlip ? Kit.orderFlip(forms[gid].card) : null;   // Ш6: строки переезжают плавно (FLIP)
    ordApply(gid, res);
    edited(gid);
    if (play) play();
    return true;
  }
  // стрелка ↑↓ строки (key — id выхода) или уровня («@id»): тот же ход; фокус — на ту же стрелку своей строки (имена
  // выходов в разных уровнях могут совпасть — REV-order П-1), ушла — на ручку
  function ordArrow(gid, key, dir, label) {
    const m = ordModel(gid), at = Kit.orderAt(m, key), to = at ? Kit.orderStep(m, at, dir) : null;
    if (!to || !ordMove(gid, at, to, "arrow")) return;
    const card = forms[gid].card;
    if (!card || !card.querySelector) return;
    const b = label ? card.querySelector('[data-ord-row="' + CSS.escape(key) + '"] button[aria-label="' + CSS.escape(label) + '"]') : null;
    const g = card.querySelector('[data-ord-grip="' + CSS.escape(key) + '"]');
    try { (b && !b.disabled ? b : g || b).focus(); } catch (e) { /* узел ушёл */ }
  }
  // «Способ выбора»: «По порядку (вручную)» — флаг уровня с порядком, как на экране; другой способ — флаг снят
  function setMethod(gid, tr, v) {
    const g = forms[gid].draft;
    if (v === "manual") { tr.exits = shownOrder(gid, g, tr); tr.order = "manual"; } else { delete tr.order; tr.method = v; }
    edited(gid);
  }
  // «Вернуть автовыбор»: флаг снят; пока не сохранено — и порядок, как был (состав тот же)
  function autoBack(gid, tr) {
    const bt = (forms[gid].base.tiers || []).find((x) => x.id === tr.id);
    delete tr.order;
    if (bt && bt.order !== "manual" && sameSet(bt.exits, tr.exits)) tr.exits = bt.exits.slice();
    edited(gid);
  }
  // строка под шапкой уровня: что значат ряды (по способу), «пересчитаются после сохранения», «сила неизвестна»
  // Ш6 (макет): ряды есть — их причина строкой над каждым рядом (rowWhy), под шапкой ничего; здесь — только «нет рядов»
  // и уровень из выходов обоих видов (сравнение к своей норме — словами)
  function ordNote(gid, g, tr, mode, rk) {
    if (mode === "free" || tr.exits.length < 1) return "";
    if (rk.st === "changed" || rk.pv) return t(dirtyOf(gid) ? "ep.ord.note.changed" : "ep.ord.note.pending");
    if (rk.st !== "ok") return t(mode === "locked" ? "ep.ord.note.per_connection" : "ep.ord.note.none");
    const r = rk.r;
    if (r.by === "x_norm" && !r.nodata) return t("ep.ord.note.x_norm", { pct: K.fmtInt(tr.tolerance_pct === undefined ? 20 : tr.tolerance_pct) });
    if (r.by === "least_conn" && !r.nodata) return t("ep.ord.note.least_conn");
    return "";
  }
  // строки «Что изменится» при «Сохранить» (PLAN-order §3.3, §3.4): ручной порядок включён или снят; первым стал другой
  // уровень — трафик переедет (возврат на основной уровень — через hold_min; «по соединениям» — сразу)
  function ordImpact(f) {
    const out = [], bt = f.base.tiers || [], dt = f.draft.tiers || [], ru = (f.draft.role || "abroad") === "ru";
    dt.forEach((tr, i) => {
      const b = bt.find((x) => x.id === tr.id), was = !!b && b.order === "manual", now = tr.order === "manual";
      if (now && !was) out.push(t("ep.ord.saveManual", { n: tierLabel(tr, i) }));
      else if (was && !now) out.push(t("ep.ord.saveAuto", { n: tierLabel(tr, i) }));
      else if (was && now && sameSet(b.exits, tr.exits) && b.exits.join("\n") !== tr.exits.join("\n")) out.push(t("ep.ord.saveOrder", { n: tierLabel(tr, i) }));
    });
    const both = (a, o) => a.map((x) => x.id).filter((id) => o.some((y) => y.id === id));
    const bo = both(bt, dt), dO = both(dt, bt);
    // внутренняя группа: два шага поменялись местами — так и сказано (макет В1 · 2); строка о первом уровне ниже — тоже
    // (REV-order П-4: раньше здесь был выход из функции)
    if (ru && bo.length === dO.length) {
      const d = bo.map((id, i) => (id !== dO[i] ? i : -1)).filter((i) => i >= 0);
      if (d.length === 2 && bo[d[0]] === dO[d[1]] && bo[d[1]] === dO[d[0]]) {
        const at = (id) => dt.findIndex((x) => x.id === id) + 1;
        out.push(t("ep.ord.ruSwap", { g: groupLabel(f.draft.id), a: K.fmtInt(at(dO[d[0]])), b: K.fmtInt(at(dO[d[1]])) }));
      }
    }
    // внутренняя группа: ключ бросили на ключ другого шага — два ключа в одном шаге; только явно и с подписью (макет В2,
    // REV-order С-2): ключ, которого в этом шаге не было, а в другом шаге — был
    if (ru) dt.forEach((tr) => {
      const b = bt.find((x) => x.id === tr.id), host = b ? tr.exits.filter((id) => b.exits.indexOf(id) >= 0) : [];
      if (!host.length) return;
      tr.exits.forEach((id) => {
        if (host.indexOf(id) < 0 && bt.some((x) => x.id !== tr.id && (x.exits || []).indexOf(id) >= 0)) out.push(t("ep.ord.ruJoin", { g: groupLabel(f.draft.id), a: exitName(id), b: exitName(host[0]) }));
      });
    });
    if (dt.length > 1 && bo.length && dO.length && bo[0] !== dO[0] && dt[0].exits.length) {
      const rtp = f.draft.return_to_primary || {};
      const key = f.draft.id === "main" && f.draft.per_connection ? "ep.ord.saveTiersConn" : rtp.enabled === false ? "ep.ord.saveTiersNoBack" : "ep.ord.saveTiers";
      out.push(t(key, { n: tierLabel(dt[0], 0), min: K.fmtInt(rtp.hold_min || 10) }));
    }
    return out;
  }
  // что в строке выхода от рядов: метка ряда / места, доля, число отклика, по которому выбирает сервер
  function ordCell(rk, mode, id, ei, reserve) {
    const r = rk && rk.st === "ok" ? rk.r : null, out = r ? (r.out || []).find((x) => x.id === id) : null;
    // ручной уровень — строгая очередь: место — число и у того, кто не участвует (причина — фишкой; REV-order С-3)
    if (mode === "free") return Object.assign({ tag: K.fmtInt(ei + 1), tip: t("ep.ord.qt", { n: ei + 1 }) }, out ? { out: tk("ep.ord.why.", out.why) } : {});
    if (out) return { out: tk("ep.ord.why.", out.why), tag: "—" };
    if (!r) return { tag: "" };
    let at = null;
    r.rows.forEach((row, ri) => row.forEach((x) => { if (x.id === id) at = { ri, x }; }));
    if (!at || r.nodata || r.by === "even" || r.by === "per_connection") return { tag: "" };
    const res = { tag: rankStatus(at.ri, reserve), tip: rankStatusTip(at.ri, reserve) };
    if (r.by === "weights" || r.by === "capacity") res.share = t("ep.ord.share", { p: K.fmtInt(Math.round((at.x.share || 0) * 100)) });
    if (r.by === "rtt" && typeof at.x.v === "number") res.ms = { text: t("ep.ms", { n: K.fmtInt(at.x.v) }), tip: t(r.rtt_kind === "http" ? "ep.ord.httpT" : "ep.ord.msT") };
    // к своей норме (выходы обоих видов) — тоже мс строки: «× 1,1» на экране не показываем (решение владельца 03.11)
    const row = rowOf(id);
    if (r.by === "x_norm" && row && typeof row.rttMs === "number") res.ms = { text: t("ep.ms", { n: K.fmtInt(Math.round(row.rttMs)) }), tip: t("ep.ord.xnT") };
    if (r.by === "least_conn" && typeof at.x.v === "number") res.ms = { text: K.fmtInt(Math.round(at.x.v)), tip: t("ep.ord.note.least_conn") };
    return res;
  }
  // подпись линии вставки: бросили в другой автоуровень — место не важно, «встанет по силе» (zone: линии нет, рамка у
  // уровня — макет П5). Внутренняя группа: бросок на ключ другого шага — «в один шаг с «…»» (target: шаг подсвечен
  // целиком, макет В2; REV-order С-2) — ключ, над которым палец или указатель, иначе первый ключ шага
  function ordTip(gid, m, from, to, hit) {
    if (to.s === undefined || to.s === from.s) return "";
    const sec = m.sections[to.s];
    if (!sec || !sec.items.length) return "";
    if (m.steps) return { text: t("ep.ord.oneStep", { name: exitName(sec.items[hit && typeof hit.i === "number" ? hit.i : 0] || sec.items[0]) }), target: true };
    return sec.mode === "ranked" ? { text: t("ep.ord.byStrength"), zone: true } : "";
  }
  // ── Вид «Уровней» (PLAN-order Ш6, макет Claude Design «Порядок в группах» r1, классы ko-*): ряд силы — метка «Р1» и
  // причина строкой над рядом, линия от метки к его строкам; полоска силы перед числом (сначала графика); «Не участвуют
  // · N» с причиной фишкой; правка до «Сохранить» — подложка строки и «было: …» ───────────────────────────────────────
  const OUT_TONE = { degraded: "warning", standby: "default", off: "default", unknown: "default", nometric: "default" };
  // допуск «равных» у «Лучшего отклика» — как у ядра (assign._tol): max(tolerance_ms, tolerance_pct от лучшего)
  function tolMs(tr, r) {
    const ms = tr.tolerance_ms === undefined ? 30 : tr.tolerance_ms, pct = tr.tolerance_pct === undefined ? 20 : tr.tolerance_pct;
    const vs = (r.rows[0] || []).map((x) => x.v).filter((v) => typeof v === "number");
    return Math.max(Number(ms) || 0, vs.length ? Math.round((Math.min(...vs) * (Number(pct) || 0)) / 100) : 0);
  }
  // причина ряда ri (строка с меткой над рядом); "" — метка у первой строки ряда (по весам Р2).
  // 3.3.7.16 (доска r1): к норме — «равны: каждый не дальше 20 % от своей нормы» / «очередь: хуже своей нормы…»; «По
  // скорости» — «доли по скорости приёма · последний тест 2 ч назад» (замеры старые — «по старым замерам»; идёт «Измерить
  // скорость всех» — «доли пересчитываются по мере замеров»); замеров нет — «скорость ещё не измерялась — до теста поровну»
  // one — в шапке уровня из одного ряда (владелец 13.11): число выходов этого ряда; слова — о нём, со строчной после «·»
  // (REV-LAYOUT-2LEVELS F5, F6): без «новые идут во все ряды» (строк рядов нет) и без «поровну» у одного выхода
  function rowWhy(tr, r, ri, gid, one) {
    if (!r) return "";
    if (r.by === "per_connection") return ri || one === 1 ? "" : t("ep.ord.rw.conn");
    if (r.nodata && r.by === "least_conn") return ri ? "" : t("ep.ord.one.sessions");
    if (r.nodata && r.rtt_kind === "http") return ri ? "" : t(one === 1 ? "ep.ord.one.http1" : "ep.ord.one.http");
    if (r.nodata && one) return ri ? "" : t(r.by === "capacity" ? (one > 1 ? "ep.ord.one.spd" : "ep.ord.one.spd1") : (one > 1 ? "ep.ord.one.rtt" : "ep.ord.one.rtt1"));
    if (r.nodata) return ri ? "" : t(r.by === "capacity" ? "ep.ord.spdNone" : "ep.ord.note.nodata_rtt");
    if (r.by === "rtt") return ri ? t("ep.ord.rw.queue", { n: ri }) : t("ep.ord.rw.rtt", { ms: K.fmtInt(tolMs(tr, r)) });
    if (r.by === "least_conn") return ri ? t("ep.ord.rw.queue", { n: ri }) : t("ep.ord.rw.conns");
    const pct = K.fmtInt(tr.tolerance_pct === undefined ? 20 : tr.tolerance_pct);
    if (r.by === "x_norm") return t(ri ? "ep.ord.rw.x2" : "ep.ord.rw.x1", { pct });
    if (r.by === "capacity" && !ri && gid) {
      if (sqLive(sqFor(gid, tr))) return t("ep.ord.rw.capRun");
      const age = capAge(gid, tr);
      if (age) return t(age.old ? "ep.ord.rw.capOld" : "ep.ord.rw.cap", { t: agoText(age.ago) });
    }
    if (r.by === "weights" || r.by === "capacity") return ri ? "" : t(one ? "ep.ord.one.shares" : "ep.ord.rw.shares");
    return ri ? "" : t("ep.method.even");
  }
  // возраст замеров скорости уровня: ago — с последнего теста, old — самый старый старше суток и двух промежутков
  // теста группы (такие доли — «по старым замерам», числа серым, в шапке — «Измерить скорость всех»); замеров нет — null
  function capAge(gid, tr) {
    const ts = tr.exits.map((id) => { const r = rowOf(id); return r && r.speed && r.speed.ts > 0 ? r.speed.ts : null; }).filter((x) => x !== null);
    if (!ts.length) return null;
    const g = forms[gid] ? forms[gid].base : groupOf(gid), eh = (g && g.checks && g.checks.speed && Number(g.checks.speed.every_h)) || 6, now = Date.now() / 1000;
    return { ago: Math.max(0, now - Math.max(...ts)), old: now - Math.min(...ts) > Math.max(86400, 2 * eh * 3600) };
  }
  // «2 ч», «9 д», «5 мин» — крупной единицей
  const agoText = (sec) => K.fmtDur(sec >= 86400 ? Math.floor(sec / 86400) * 86400 : sec >= 3600 ? Math.floor(sec / 3600) * 3600 : Math.max(60, Math.floor(sec / 60) * 60));
  // «Вернуть» в строке снятого: подтверждение на месте под строкой (li.ge-ca, data-hold-row — фоновая перерисовка его
  // не закрывает), сухой прогон ?dry=1 и что изменится: встанет в уровень по силе, сторож снимет снова, если проверки не
  // пройдут. Сервер: POST gw/exits/<id>/manual {state: restore, rev} (договор R-groups-exits-api, п. 4)
  // держит ли снятого сторож (упал, нестабилен, правило, квота «снять»): после «Вернуть» сервер ставит его «проверяется»
  // (health unknown) до первой годной проверки; квота «в запас» и ручной запрет снимаются сразу
  const backHeld = (r) => !!r && ((r.rulesOn || []).length > 0 || (r.reasons || []).some((x) => x && (["dead", "unstable", "rule"].indexOf(x.code) >= 0
    || (x.code === "quota" && !(r.quota && r.quota.action === "standby")))));
  // причина «не участвует» словами (доска r1, ge-st): снят сторожем — по правилу, что держит его снятым («потери > 10 %
  // 5 мин подряд · с 18:05»), не отвечает («не отвечает с 14:20 · 3 проверки подряд»), иначе причина снимка и время;
  // ждёт первой проверки; снят вручную или выключен — причина снимка. back — «Вернуть» (снят сторожем или вручную)
  function outReason(kind, id, r, gid) {
    if (kind === "first") return { text: t("ep.ord.first"), icon: "clock" };
    const since = (x) => (x ? t("ep.ord.tk.since", { t: K.fmtTs(x) }) : "");
    const join = (a, b) => [a, b].filter(Boolean).join(" · ");
    if (!r) return { text: t("ep.ord.why.off"), icon: "circle-exclamation", tone: "bad" };
    const bad = r.pstate === "off", tone = bad ? "bad" : "warn", icon = bad ? "circle-exclamation" : "triangle-exclamation";
    if (kind === "own") return { text: join(reasonText(r) || tk("ep.ord.why.", r.pstate), since(r.stateSince)), icon, tone: "", back: !!(r.manual || r.manualWhy) };
    const ro = (r.rulesOn || [])[0], g = groupOf(r.group || gid), rl = ro && g ? (g.rules || []).find((x) => x.id === ro.id) : null;
    if (ro && ro.metric === "rtt" && ro.rttKind === "route")
      return { text: join(t("ep.ord.tk.route"), since(ro.since || r.stateSince)), icon, tone, back: true };
    if (ro && rl && rl.when) return { text: join(t("ep.ord.tk.rule", { what: ((rl.when.conds || []).map(condText).join(rl.when.match === "any" ? t("ep.or") : t("ep.and"))), hold: holdText(rl.when.hold) }), since(ro.since || r.stateSince)), icon, tone, back: true };
    if ((r.reasons || []).some((x) => x && x.code === "dead") || (bad && r.state === "dead"))
      return { text: join(t("ep.ord.tk.silent", { t: K.fmtTs(r.silentSince || r.stateSince) || "—" }), r.fails > 0 ? K.tn("ep.ord.tk.fails", r.fails) : ""), icon, tone, back: true };
    const canBack = backHeld(r) || !!(r && (r.manual || r.manualWhy)) || (r.reasons || []).some((x) => x && x.code === "quota");
    return { text: join(reasonText(r) || tk("ep.ord.why.", r.pstate), since(r.stateSince)), icon, tone, back: canBack };
  }
  // «Что изменится» у «Вернуть» — по причине снятия (REV-groups-exits-all З1): квота — снята до конца периода; правило —
  // сработает снова по своему условию и выдержке (и что сделает); иначе — сторож снимет снова, если N проверок подряд не пройдут
  function backLines(gid, tr, ti, name, r, n) {
    const out = [t(backHeld(r) ? "ep.ord.bk.check" : "ep.ord.bk.join", { name, tier: tierLabel(tr, ti) })];
    const ro = r && (r.rulesOn || [])[0], g = r && groupOf(r.group || gid), rl = ro && g ? (g.rules || []).find((x) => x.id === ro.id) : null;
    if (r && (r.reasons || []).some((x) => x && x.code === "quota")) out.push(r.quota && r.quota.reset ? t("ep.ord.bk.quota", { d: r.quota.reset }) : t("ep.ord.bk.quota0"));
    else if (rl && rl.when) out.push(t("ep.ord.bk.rule", { what: (rl.when.conds || []).map(condText).join(rl.when.match === "any" ? t("ep.or") : t("ep.and")), hold: holdText(rl.when.hold), then: tk("ep.then.", rl.then || ro.then) }));
    else out.push(K.tn("ep.ord.bk.guard", n));
    return out;
  }
  function backAction(gid, tr, ti, id, r) {
    const host = el("li", { class: "ge-ca", "data-hold-row": "egca:" + id });
    const name = exitName(id), n = (r && r.diesAfter) || 3;
    // строки собираются заново на каждой перерисовке — в actionsLive не кладём (причину неактивности берёт сборка)
    const ca = Kit.confirmAction({ label: t("ep.restore"), anywayLabel: t("ep.restoreLow"), kind: "tertiary", hostOf: () => host,
      dis: () => unsavedWhy(gid), readRev, reread,
      question: t("ep.restoreQ", { name }),
      dry: () => K.API.exits.manual(id, { state: "restore" }, true), run: (x) => K.API.exits.manual(id, { state: "restore", rev: x }),
      impact: impact(backLines(gid, tr, ti, name, r, n)),
      // снятый сторожем после «Вернуть» — «проверяется» до своей проверки (сервер: health unknown): «снова в работе» —
      // только у снятого вручную (REV-groups-exits-all С1)
      onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok") fresh.then(() => K.toast(t(backHeld(r) ? "ep.restoredCheck" : "ep.restored", { name }), "", backHeld(r) ? "info" : "success")); } });
    if (ca.el && ca.el.classList) ca.el.classList.add("ge-backw");
    return { el: ca.el, host };
  }
  // «обычно N мс» под числом — отклик хуже своей нормы больше чем на 20 % (решение владельца 03.11). Норма — поле
  // rtt_norm строки выхода (rttNorm), иначе — из отношения к норме уровня обоих видов (x_norm = отклик / норма)
  const USUAL_PCT = 20;
  function usualOf(r, x, by) {
    // число строки — то, что показано: у «Лучшего отклика» — медиана ряда (x.v), к норме — мс строки
    const ms = by === "rtt" && x && typeof x.v === "number" && x.v > 0 ? x.v : r && typeof r.rttMs === "number" && r.rttMs > 0 ? r.rttMs : null;
    if (ms === null) return "";
    const norm = r && r.rttNorm > 0 ? r.rttNorm : by === "x_norm" && x && typeof x.v === "number" && x.v > 0 ? ms / x.v : null;
    return norm && ms > norm * (1 + USUAL_PCT / 100) ? t("ep.ord.usual", { n: K.fmtInt(Math.round(norm)) }) : "";
  }
  // «↓ 184 · ↑ 61 Мбит/с»: приём — число рядов (по нему делятся доли), отдача — того же теста (speed.up строки); отдача
  // короче разгона (¼ объёма планового теста — сервер: speed.up_short) — «≈ ↑ 61» (REV-groups-exits-all З2)
  function spdText(d, r) {
    const up = r && r.speed && typeof r.speed.up === "number" ? r.speed.up : null;
    return up === null ? t("ep.ord.spdD", { d: K.fmtInt(Math.round(d)) }) : t(r.speed.upShort ? "ep.ord.spdA" : "ep.ord.spd", { d: K.fmtInt(Math.round(d)), u: K.fmtInt(Math.round(up)) });
  }
  // колонка чисел и полоска строки: «Лучший отклик» и к норме — мс (полоска — лучший / свой) и мелко «обычно N мс»; доли
  // — «· 60 %» после веса, «↓ 184 · ↑ 61 Мбит/с · 27 %», без замера — «ждёт теста скорости · ≈ 17 %» (доля — по среднему),
  // «≈ 25 %» (полоска — доля новых); Р2 и ниже — полоска приглушена. Ручной уровень — мс и полоска по отклику строк,
  // справочно (решение координатора 1); рядов нет — мс и пустая дорожка (bar: null). txt — число словами (не моно)
  function ordVal(rk, mode, id, c, r, bestMs) {
    const r0 = rk.st === "ok" && mode !== "free" ? rk.r : null, http = r0 && r0.rtt_kind === "http";
    const value = r && (http ? r.httpRankMs : r.rttMs);
    const ms = Number.isFinite(value) ? t("ep.ms", { n: K.fmtInt(Math.round(value)) }) : "—";
    let x = null, ri = -1;
    if (r0) r0.rows.forEach((row, i) => row.forEach((y) => { if (y.id === id) { x = y; ri = i; } }));
    if (!x) return { bar: mode === "free" && r && r.rttMs > 0 && isFinite(bestMs) ? bestMs / r.rttMs : null, mute: false, num: ms };
    const pct = (v) => K.fmtInt(Math.round((v || 0) * 100)) + "%", by = r0.nodata ? "even" : r0.by;
    if (by === "rtt" || by === "x_norm") {
      const vs = r0.rows[0].map((y) => y.v).filter((v) => typeof v === "number" && v > 0), best = vs.length ? Math.min(...vs) : 0;
      return { bar: typeof x.v === "number" && x.v > 0 && best ? best / x.v : null, mute: ri > 0, num: c.ms ? c.ms.text : ms, tip: c.ms ? c.ms.tip : null, usual: http ? "" : usualOf(r, x, by) };
    }
    if (by === "least_conn") {
      const vs = r0.rows[0].map((y) => y.v).filter((v) => typeof v === "number" && v >= 0), best = vs.length ? Math.min(...vs) : 0;
      const val = typeof x.v === "number" && x.v >= 0 ? x.v : 0;
      return { bar: val === 0 ? 1 : best === 0 ? 1 / (val + 1) : Math.min(1, best / val), mute: ri > 0, num: K.fmtInt(Math.round(val)), tip: t("ep.ord.note.least_conn") };
    }
    if (by === "weights") return { bar: x.share, mute: ri > 0, num: pct(x.share) };
    if (by === "capacity") {
      if (x.wait || typeof x.v !== "number") return { bar: x.share, mute: ri > 0, num: t("ep.ord.spdWait") + " · ≈ " + pct(x.share), txt: true };
      return { bar: x.share, mute: ri > 0, num: spdText(x.v, r) + " · " + pct(x.share), txt: true };
    }
    const share = (r0.rows[0].length > 1 ? "≈ " : "") + pct(x.share);
    if (r0.by === "least_conn") return { bar: x.share, mute: false, num: share, tip: t("ep.ord.note.least_conn") };
    if (http) return { bar: x.share, mute: false, num: ms + " · " + share, tip: t("ep.ord.httpT") };
    const tcp = r && (typeof r.tcpMs === "number" ? r.tcpMs : r.rttMs);
    const udp = r && (r.udpTransport || r.kind === "awg" || r.wg || r.proto === "hysteria2");
    const latency = typeof tcp === "number" ? t("ep.ms", { n: K.fmtInt(tcp) }) : udp ? "UDP" : "—";
    return { bar: x.share, mute: false, num: latency + " · " + share, tip: t(udp ? "ex.udpHint" : "ex.xt.latencyTip") };   // поровну, по соединениям, нет замеров
  }
  function ordBar(v) {
    const p = typeof v.bar === "number" && isFinite(v.bar) ? Math.max(0, Math.min(1, v.bar)) : null;
    const fill = p === null ? null : el("i");
    if (fill && fill.style) fill.style.width = Math.round(p * 100) + "%";     // CSSOM — CSP style-src 'self' это пускает
    return el("span", { class: "ko-bar" + (v.mute ? " ko-bar--mute" : "") + (p === null ? " ko-bar--none" : ""), "aria-hidden": "true" }, fill);
  }
  // «было: …» у строки, правленой до «Сохранить»: ручной уровень — ряд или место до правки; пришла из другого уровня —
  // его имя; во внутренней группе — шаг, где ключ стоял, а ход внутри шага с несколькими ключами (у него ряды Р1/Р2) —
  // как в обычной группе: ряд или место (Н-2 стенда 3.3.7.13). "" — строка на прежнем месте (автоуровень пересчитает сервер)
  function wasOf(gid, ti, id, tag, mode, rk, ei, reserve) {
    const f = forms[gid], bts = f.base.tiers || [], tr = f.draft.tiers[ti], bi = bts.findIndex((x) => (x.exits || []).indexOf(id) >= 0);
    if (bi < 0) return "";
    if ((f.draft.role || "abroad") === "ru" && (bts[bi].id !== tr.id || bi !== ti)) return t("ep.ru.stepN", { n: bi + 1 });
    if (bts[bi].id !== tr.id) return tierLabel(bts[bi], bi);
    if (mode !== "free") return "";
    // ручная база — место до правки против места сейчас (у «не участвует» метки «—» нет: REV-order С-3)
    if (bts[bi].order === "manual") { const p = bts[bi].exits.indexOf(id); return p !== ei ? K.fmtInt(p + 1) : ""; }
    let was = "";
    if (rk.r) rk.r.rows.forEach((row, i) => { if (row.some((y) => y.id === id)) was = rankStatus(i, reserve); });   // «не участвовал» — без «было»
    return was && was !== tag ? was : "";
  }
  // ⓘ у «Отклика»: по какому числу выбирает сервер (медиана последних 10 замеров; к норме — отношение)
  function ordInfo(by) {
    return infoPop(el("button", { type: "button", class: "gx-ib", "aria-label": t("ep.ord.msL") }, K.icon("circle-info", 14)), "", t(by === "http" ? "ep.ord.httpT" : by === "rtt" ? "ep.ord.msT" : "ep.ord.xnT"), null, "gx-pop--l");
  }
  // шапка колонок уровня (на узкой части не видна): у зарубежной — одна подпись над полоской и числом (доска r1,
  // вопрос 5); у внутренней группы — «Состояние», силы нет (выход выбирается по шагам)
  // шапка колонок — одна над всеми уровнями группы (владелец 13.11, «компактная таблица»): heads — [{rk, mode, tr}] уровней
  // с выходами. Подпись числа — общая, если у всех уровней одна; разная — «Отклик · доля» (что именно — в выборе способа
  // в полосе уровня)
  function colHead(ru, heads) {
    // у внутренней группы число — отклик; рядов нет, а способ «По весам» — в колонке поле веса
    const byOf = (h) => (ru || h.mode === "free" ? "" : h.rk.st !== "ok" ? (h.tr && h.tr.method === "weights" ? "weights" : "") : h.rk.r.nodata && h.rk.r.by !== "capacity" ? "even" : h.rk.r.by);   // «По скорости» без замеров — «Скорость · доля» (доска r1)
    const keyOf = (by) => (by === "weights" ? "ep.ord.col.w" : by === "capacity" ? "ep.ord.col.cap" : by === "least_conn" ? "ep.ord.col.conns" : by === "even" || by === "per_connection" ? "ep.ord.col.share" : "ep.rtt");
    const hs = heads.some((h) => h.n) ? heads.filter((h) => h.n) : heads;   // уровень, где числа нет ни у одной строки (все сняты), подпись не решает
    const bys = hs.map((h) => !ru && h.mode !== "free" && h.rk.st === "ok" && h.rk.r.rtt_kind === "http" ? "http" : byOf(h));
    const keys = bys.map((by) => by === "http" ? "ep.ord.http" : keyOf(by)).filter((k, i, a) => a.indexOf(k) === i);
    const num = keys.length === 1 ? keys[0] : "ep.ord.col.mix";
    const by = bys.find((b) => b === "http" || b === "rtt" || b === "x_norm"), info = by ? ordInfo(by) : null;
    // доска r1 (вопрос 5): у зарубежной — одна подпись над полоской и числом («Отклик», «Доля», «Скорость · доля»): полоска
    // показывает то же число, своего столбца «Сила» нет
    if (!ru) return el("div", { class: "ko-ch" }, el("span", { class: "ko-ch__o" }), el("span", { text: t("ep.ord.col.exit") }), el("span", { text: t("ep.ord.col.node") }),
      el("span", { class: "ko-ch__num ge-ch1" }, el("span", { text: t(num) }), info), el("span", { text: t("ep.ord.col.dev") }));
    return el("div", { class: "ko-ch" }, el("span", { class: "ko-ch__o" }), el("span", { text: t("ep.ru.key") }), el("span", { text: t("ep.ord.col.node") }),
      el("span", { text: t("ep.chStates") }), el("span", { class: "ko-ch__num" }, el("span", { text: t(num) }), info),
      el("span", { text: t("ep.ord.col.dev") }));
  }
  // ── «Измерить скорость всех» (решение владельца 03.11; договор stand/logs/R-groups-exits-api.md) ─────────────────
  // Очередь идёт на сервере (юнит kaskad-gw-speedq), панель показывает. Опрос GET /api/gw/speedtest — раз в 2 с, пока
  // очередь queued/running и часть на экране; иначе — при входе и по отпечатку (K.fpSub: часть speedq). Строки замера —
  // «в очереди · N», «меряю… ↓ 84 Мбит/с» (число и полоска меняются на месте, без перерисовки), итог, «не удалось —
  // причина»; в шапке уровня — «Измерено 2 из 6 · Остановить». Отказ бюджета (409 over_budget) — подтверждение под шапкой
  // с «Измерить всё равно» (force); «уже идёт» — показать идущую; «нечего» — причина первого пропуска
  const SQ_MS = 2000, SQ_DONE_S = 900;                      // опрос во время очереди; итог «Измерено …» виден 15 мин
  const SQ = { q: null, timer: null, seq: 0, sig: "", ask: null, busy: null, off: null };
  const sqLive = (q) => !!q && (q.state === "queued" || q.state === "running");
  const sqRecent = (q) => !!q && !sqLive(q) && Date.now() / 1000 - (Number(q.ended) || Number(q.hb) || 0) < SQ_DONE_S;
  const sqFor = (gid, tr) => { const q = SQ.q; return q && q.group === gid && (!q.tier || q.tier === tr.id) ? q : null; };
  const sqItem = (q, id) => (q && Array.isArray(q.items) ? q.items.find((x) => x && x.id === id) || null : null);
  // место в очереди: «в очереди · 1, 2, 3» — по порядку ждущих
  function sqQueuedPos(q) {
    const out = {};
    let n = 0;
    ((q && q.items) || []).forEach((x) => { if (x && (x.state === "queued" || x.state === "wait")) out[x.id] = ++n; });
    return out;
  }
  // подпись для перерисовки блоками ядра: состояния строк, без живых байтов и Мбит/с (их меняет sqPaintLive на месте)
  const sqSig = () => { const q = SQ.q; return JSON.stringify([q ? [q.id, q.state, q.stop || null, q.ended || null, q.group, q.tier || null,
    (q.items || []).map((x) => [x.id, x.state, x.phase || "", x.down === undefined ? null : x.down, x.up === undefined ? null : x.up, x.why || ""])] : null, SQ.busy, SQ.ask ? SQ.ask.key : null]); };
  const sqMounted = () => !!cardsBox && cardsBox.isConnected && typeof document !== "undefined" && !document.hidden;
  function sqLoad() {
    const seq = ++SQ.seq;
    clearTimeout(SQ.timer);
    SQ.timer = null;
    return K.API.exits.speedQueue().then((res) => { if (seq === SQ.seq) sqSet(res && res.queue); }, () => { /* сервер прошлой версии или нет связи — как было */ })
      .then(() => { if (seq === SQ.seq && sqLive(SQ.q) && sqMounted()) SQ.timer = setTimeout(sqLoad, SQ_MS); });
  }
  function sqSet(q) {
    const was = SQ.q;
    SQ.q = q && typeof q === "object" && q.id ? q : null;
    const done = (x) => (x && x.counts ? (Number(x.counts.done) || 0) + (Number(x.counts.failed) || 0) : 0);
    // замер выхода закончился — его скорость уже в строке выхода и в рядах сервера: перечитать выходы
    if (was && SQ.q && was.id === SQ.q.id && done(was) !== done(SQ.q)) K.loadAll(["exits"]);
    const sig = sqSig();
    if (sig !== SQ.sig) { SQ.sig = sig; K.refresh(); } else sqPaintLive();
  }
  // живая цифра «меряю… ↓ 84 Мбит/с» и полоска — на месте (раскрытые строки, фокус и выпадашки не трогаются)
  function sqPaintLive() {
    const q = SQ.q;
    if (!q || !cardsBox || !cardsBox.querySelectorAll) return;
    cardsBox.querySelectorAll("[data-sq-live]").forEach((n) => {
      const x = sqItem(q, n.getAttribute("data-sq-live"));
      if (!x || x.state !== "run") return;
      const d = Number(x.mbps) || 0, text = t(x.phase === "up" ? "ep.ord.runNowUp" : "ep.ord.runNow", { d: K.fmtInt(Math.round(d)) });
      if (n.textContent !== text) n.textContent = text;
      const li = n.closest("[data-ord-row]"), fill = li ? li.querySelector(".ko-bar > i") : null, sec = li ? li.closest("[data-ord-sec]") : null;
      const max = sec ? Number(sec.getAttribute("data-sq-max")) || 100 : 100;
      if (fill && fill.style) fill.style.width = Math.round(Math.min(1, d / max) * 100) + "%";
    });
  }
  function sqStart(gid, tid, force) {
    const key = gid + ":" + tid;
    if (SQ.busy) return;
    SQ.busy = key;
    SQ.ask = null;
    K.refresh();
    K.API.exits.speedAll(gid, { tier: tid, force: !!force }).then((res) => { SQ.busy = null; sqSet(res && res.queue); sqLoad(); }, (e) => {
      SQ.busy = null;
      const code = e && e.code, d = (e && e.data) || {};
      if (code === "over_budget") SQ.ask = { key, gid, tid, d };
      else if (code === "busy") { if (d.queue) sqSet(d.queue); K.toast(t("ep.ord.runBusy"), "", "info"); sqLoad(); }
      else if (code === "nothing") { const x = (Array.isArray(d.items) ? d.items : []).find((y) => y && (y.why_text || y.why)); K.toast(t("ep.ord.runNothing"), x ? String(x.why_text || x.why) : "", "warning"); }
      else K.toast(t("kit.failed"), (e && e.message) || "", "danger");
      SQ.sig = "";
      K.refresh();
    });
  }
  function sqStop() {
    K.API.exits.speedStop().then((res) => sqSet(res && res.queue), (e) => K.toast(t("kit.failed"), (e && e.message) || "", "danger"));
  }
  // строка в шапке уровня (доска r1 g-run-0 / g-run / g-run-done): «Измерить скорость всех» и цена — у «По скорости», когда
  // замеров нет, кто-то ждёт теста или замеры старые (тест группы включён); идёт замер — полоска, «Измерено 2 из 6 ·
  // Остановить», «можно уйти со страницы»; закончился (15 мин) — «Измерено 5 из 6 · 1 не удалось · 14:32»
  function sqHead(gid, tr, rk, mode) {
    const q = sqFor(gid, tr);
    if (q && (sqLive(q) || sqRecent(q))) {
      const c = q.counts || {}, total = Number(c.total) || 0, done = Number(c.done) || 0, failed = Number(c.failed) || 0, live = sqLive(q);
      const at = K.fmtTs(q.ended || q.hb), a = K.fmtInt(done), b = K.fmtInt(total);
      const text = live ? t("ep.ord.runN", { a, b }) : q.state === "stopped" ? t("ep.ord.runStopped", { a, b, t: at })
        : q.state === "done" ? (failed ? t("ep.ord.runDone", { a, b, f: K.fmtInt(failed), t: at }) : t("ep.ord.runDone0", { a, b, t: at })) : t("ep.ord.runLost", { a, b, t: at });
      const bar = ordBar({ bar: total ? (done + failed) / total : 0 });
      bar.classList.add("ge-run__bar");
      return el("div", { class: "ge-hx ge-run", role: "status" }, bar, el("b", { class: "ge-run__n", text }),
        live && !q.stop ? U.btn(t("ep.ord.runStop"), "link", sqStop) : null, live ? el("span", { class: "ge-hx__t", text: t("ep.ord.runSrv") }) : null);
    }
    if (mode !== "ranked" || rk.st !== "ok" || rk.pv || !rk.r || rk.r.by !== "capacity") return null;
    const sp = (forms[gid].base.checks && forms[gid].base.checks.speed) || {};
    const age = capAge(gid, tr), want = rk.r.nodata || rk.r.rows.some((row) => row.some((x) => x.wait)) || !age || age.old;
    if (!sp.enabled || !want) return null;
    // сколько измерит сервер — как queue._skip_why: без выключенных, «без теста скорости», снятых («off») и не проверенных
    const n = tr.exits.filter((id) => { const r = rowOf(id); return !!r && r.enabled !== false && !r.speedSkip && r.pstate !== "off" && r.pstate !== "unknown"; }).length;
    if (!n) return null;
    // цена — приём и отдача в полную меру теста (max_mb каждое), как считает сервер в плане (need_b); своя ссылка — без ↑
    const pr = (pol() && pol().policy.probes && pol().policy.probes.speed) || {}, mb = (Number(pr.max_mb) || 10) * (upOn(sp) ? 2 : 1);
    const busy = SQ.busy === gid + ":" + tr.id;
    const b = U.btn(t("ep.ord.runAll"), "tertiary", () => sqStart(gid, tr.id, false), { icon: "gauge" });
    b.disabled = busy || !!SQ.busy;
    if (busy) b.setAttribute("aria-busy", "true");
    return el("div", { class: "ge-hx" }, b, el("span", { class: "ge-hx__t", text: t("ep.ord.runCost", { v: K.fmtBytes(n * mb * 1048576), n: K.tn("ep.exitsN", n) }) }));
  }
  // отказ бюджета (409 over_budget): подтверждение под шапкой уровня — сколько осталось на сегодня, сколько нужно, по
  // очереди, сверх бюджета; «Измерить всё равно» — тот же запрос с force (месячный бюджет держит сервер)
  function sqAsk(gid, tr) {
    const a = SQ.ask;
    if (!a || a.key !== gid + ":" + tr.id) return null;
    const d = a.d || {}, need = Number(d.need_b) || 0, left = Math.max(0, Number(d.left_b) || 0), all = Number(d.day_b) || 0, n = Number(d.n) || 0;
    const go = U.btn(t("ep.ord.budgetGo"), "primary", () => sqStart(gid, tr.id, true));
    const no = U.btn(t("c.cancel"), "tertiary", () => { SQ.ask = null; SQ.sig = ""; K.refresh(); });
    return el("div", { class: "kk-ca", role: "group", "aria-label": t("ep.ord.budgetQ") }, el("div", { class: "kk-ca__q", text: t("ep.ord.budgetQ") }),
      el("div", { class: "kk-ca__t kk-ca__t--warning", text: t("ep.ord.budget", { left: K.fmtBytes(left), all: K.fmtBytes(all), need: K.fmtBytes(need) }) }),
      el("span", { class: "kk-ca__t", text: t("kit.what") }),
      el("ul", { class: "kk-ca__lines" }, n ? el("li", { text: K.tn("ep.ord.bd.order", n) }) : null, need > left ? el("li", { text: t("ep.ord.bd.over", { v: K.fmtBytes(need - left) }) }) : null),
      el("div", { class: "kk-ca__acts" }, no, go));
  }
  // ── плавная перестановка (решение владельца 03.11; доска r1 «Анимация перестановки»): FLIP через Web Animations API —
  // место строки до перерисовки − место после → translateY(Δ) → 0, 240 мс, только transform. Переезжают строки, у
  // которых сменилось место в своём уровне (сдвиг всего списка — нет); поднимается — поверх (ge-moving), опускается — под
  // (ge-moving-dn); высота списка на время переезда — не меньше прежней. prefers-reduced-motion и «Анимации: выкл.»
  // (data-motion="off") — сразу. flipPrep(root) — до перерисовки, play() — после
  const FLIP_MS = 240, FLIP_EASE = "cubic-bezier(.2, .7, .2, 1)";
  function motionOff() {
    try { return document.documentElement.dataset.motion === "off" || matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (e) { return true; }
  }
  function flipPrep(root) {
    if (!root || typeof root.querySelectorAll !== "function" || motionOff()) return null;
    const was = new Map();
    root.querySelectorAll("[data-ord-sec]").forEach((sec) => {
      const sid = sec.getAttribute("data-ord-sec"), top = sec.getBoundingClientRect().top, ul = sec.querySelector(".kk-eg-exits");
      sec.querySelectorAll("[data-ord-row]").forEach((n, i) => { was.set(sid + "/" + n.getAttribute("data-ord-row"), { y: n.getBoundingClientRect().top - top, i }); });
      if (ul) was.set("h:" + sid, { h: ul.getBoundingClientRect().height });
    });
    return () => {
      if (!root.isConnected) return;
      root.querySelectorAll("[data-ord-sec]").forEach((sec) => {
        const sid = sec.getAttribute("data-ord-sec"), top = sec.getBoundingClientRect().top;
        let moved = false;
        sec.querySelectorAll("[data-ord-row]").forEach((n, i) => {
          const b = was.get(sid + "/" + n.getAttribute("data-ord-row"));
          if (!b || b.i === i || typeof n.animate !== "function") return;
          const dy = b.y - (n.getBoundingClientRect().top - top);
          if (Math.abs(dy) < 1) return;
          moved = true;
          const cls = dy > 0 ? "ge-moving" : "ge-moving-dn";
          n.classList.add(cls);
          const an = n.animate([{ transform: "translateY(" + Math.round(dy) + "px)" }, { transform: "none" }], { duration: FLIP_MS, easing: FLIP_EASE });
          an.onfinish = an.oncancel = () => n.classList.remove(cls);
        });
        const ul = sec.querySelector(".kk-eg-exits"), h = was.get("h:" + sid);
        if (moved && ul && h && ul.style && ul.getBoundingClientRect().height < h.h) {
          ul.style.minHeight = Math.round(h.h) + "px";
          setTimeout(() => { ul.style.minHeight = ""; }, FLIP_MS);
        }
      });
    };
  }
  function tiersBlock(gid) {
    const f = forms[gid], g = f.draft;
    const ru = (g.role || "abroad") === "ru";
    // строка «Уровни» с «Разложить заново» справа и подтверждением под ней (F14, rgHead)
    // 3.3.7.16 (доска r1): у зарубежной группы подсказка «Уровней» — одна строка; что такое группа и уровни — в ⓘ «Способа
    // выбора». У российской (шаги) — как была
    // компактная таблица (владелец 13.11): одна шапка колонок над уровнями, уровень — полосой в той же сетке (ko-blk:
    // колонки и ширина таблицы — у блока, одни у всех уровней)
    const box = el("div", { class: "kk-eg-blk ko-blk" + (ru ? " ko-ru" : g.tiers.some((x) => x.method === "weights") ? " ko-wg" : "") }, rgHead(gid, sub(t("ep.tiers"), t(ru ? "ep.tiersText" : "ep.tiersLine"))),
      ru ? el("p", { class: "kk-g2__gl" }, K.icon("circle-info", 14), el("span", { text: t("ep.groupVsTier") })) : null,
      ru && !countExits(g) ? el("p", { class: "gx-hint", text: t("ep.ru.emptyGroup") }) : null);
    const model = ordModel(gid), opts = ordOpts(gid), lifted = Kit.orderLifted ? Kit.orderLifted("eg:" + gid) : null;
    const can = (key, dir) => { const at = Kit.orderAt(model, key), to = at ? Kit.orderStep(model, at, dir) : null; return !!to && Kit.orderMove(model, at, to, opts).ok; };
    // ↑↓ строки — только внутри уровня (владелец 13.11: «без мёртвых кнопок»): некуда — стрелки нет (место остаётся);
    // в другой уровень — ручкой (мышь, палец, клавиатура) и «Перенести в уровень…» в «⋯» строки
    const canIn = (key, dir) => { const at = Kit.orderAt(model, key), to = at ? Kit.orderStep(model, at, dir) : null;
      return !!to && to.s === at.s && to.i !== undefined && Kit.orderMove(model, at, to, opts).ok; };
    const heads = [], secs = [];
    const active = K.liveMark && K.liveMark("groups")?.[gid]?.active_tier;
    const where = (s) => (ru ? t("ep.ru.stepN", { n: s + 1 }) : tierLabel(g.tiers[s], s));
    g.tiers.forEach((tr, ti) => {
      const sec = model.sections[ti], mode = sec.mode, rk = rankOf(gid, tr);
      const reserve = !ru && !!active && active !== tr.id;
      // способ выбора и вес — не поля набора (policy.PRESET_KEYS): их правка набор не меняет; «По порядку (вручную)» —
      // флаг уровня (способ остаётся), у «по соединениям» его нет: порядок там не действует
      const items = methodsOf(g, tr).map((m) => ({ v: m, l: t("ep.method." + m) }));
      // у шага внутренней группы из одного ключа порядка нет (REV-order П-3)
      if ((mode !== "locked" && !(ru && tr.exits.length < 2)) || tr.order === "manual") items.push({ v: "manual", l: t("ep.method.manual") });
      const meth = U.select(items, tr.order === "manual" ? "manual" : tr.method, (v) => setMethod(gid, tr, v), { aria: t("ep.methodName", { n: tierLabel(tr, ti) }) });
      // «По порядку (вручную)» в поле 176 px может не уместиться — полное имя подсказкой (REV-order, отклонение 6)
      meth.title = (items.find((x) => x.v === (tr.order === "manual" ? "manual" : tr.method)) || {}).l || "";
      // убрали уровень, выбранный в «Куда встают новые» — поле снова «на последний» (иначе ядро не примет политику:
      // ep.err.new_tier; REV-plan З-2). Поднять / опустить уровень — тот же ход, что ручка в шапке
      const tmenu = U.menu([{ label: t("ep.tierRename"), on: () => tierRename(gid, ti) },
        can("@" + tr.id, -1) ? { label: t("ep.ord.tierUp"), on: () => ordArrow(gid, "@" + tr.id, -1) } : null,
        can("@" + tr.id, 1) ? { label: t("ep.ord.tierDown"), on: () => ordArrow(gid, "@" + tr.id, 1) } : null,
        g.tiers.length > 1 && !tr.exits.length ? { label: t("ep.tierDrop"), on: () => { g.tiers.splice(ti, 1); if (g.new_exits_tier === tr.id) g.new_exits_tier = "last"; edited(gid); } } : null].filter(Boolean), { label: tierLabel(tr, ti) });
      const tgrip = g.tiers.length > 1 ? Kit.orderGrip({ key: "@" + tr.id, name: tierLabel(tr, ti), pressed: lifted === "@" + tr.id }) : null;
      const bt = (f.base.tiers || []).find((x) => x.id === tr.id), mWas = bt && bt.method !== tr.method ? t("ep.ord.was", { x: tk("ep.method.", bt.method) }) : "";
      // ряды сервера (−1 — вне рядов: ручной, «не участвуют», рядов нет). Владелец 13.11 («группы… было более
      // лаконично»): ряд один — все выходы «равны» — строки ряда с меткой «Р1» нет, его причина — приглушённо в шапке
      // уровня после числа выходов («2 выхода · равны: до +30 мс от лучшего»; «Поровну» — уже в выборе способа; у
      // единственного выхода «равны» не о чем — без неё, кроме «замеров ещё нет»); строки рядов — только у двух и больше.
      // «Включить тест скорости» у причины — строкой, как была
      const r0 = rk.st === "ok" && mode !== "free" ? rk.r : null, sp0 = (f.base.checks && f.base.checks.speed) || {};
      const one = !ru && !!r0 && r0.rows.length === 1 && !(r0.nodata && r0.by === "capacity" && !sp0.enabled);
      // F4 (REV-LAYOUT-2LEVELS): слова ряда — о выходах в нём; снятые сторожем и ждущие проверки — вне ряда: «4 выхода ·
      // 3 в работе · равны: …», а не «4 выхода · равны» с неработающим среди «равных»
      const nOne = one ? r0.rows[0].length : 0;
      const oneWhy = one && (r0.nodata || (r0.by !== "even" && nOne > 1)) ? rowWhy(tr, r0, 0, gid, nOne) : "";
      const nEx = K.tn(ru ? "ep.ru.keysN" : "ep.exitsN", tr.exits.length) + (one && reserve ? " · " + t("ep.ord.st.standby") :
        oneWhy && nOne < tr.exits.length ? " · " + t("ep.ord.one.inUse", { n: K.fmtInt(nOne) }) : "");
      const metric = r0 && !r0.nodata && ["tcp", "http"].includes(r0.rtt_kind) ? " · " + r0.rtt_kind.toUpperCase() : "";
      const head = el("div", { class: "kk-eg-tier__h" + (mWas ? " is-dirty" : ""), "data-ord-head": tr.id },
        // имя и «N выходов» — своим блоком за ручкой: перенесённая вторая строка встаёт под имя, а не под ручку
        el("span", { class: "kk-eg-tier__tt" }, tgrip, el("span", { class: "kk-eg-tier__tn" }, el("b", { text: tr.name ? t("ep.tierHead", { n: ti + 1, name: tr.name }) : t("ep.tierN", { n: ti + 1 }) }),
          el("span", { class: "gx-desc", "data-ord-one": oneWhy ? tr.id : null, text: nEx + metric + (oneWhy ? " · " + oneWhy : "") }))),
        // справа — ⓘ способа и поле (подписи «Способ выбора» в полосе нет: она — заголовком подсказки, у поля — имя для диктора)
        el("span", { class: "kk-eg-l kk-eg-tier__m" }, mWas ? el("span", { class: "ko-was", text: mWas }) : null, methodInfo(!ru)),
        el("span", { class: "kk-eg-tier__pw" }, meth), tmenu, ru ? null : sqHead(gid, tr, rk, mode));
      const note = ordNote(gid, g, tr, mode, rk);
      // порядок держит фокус или поднятая строка, а ряды у сервера уже другие — строки стоят, «показать» переставит
      const upd = rk.upd ? el("p", { class: "ko-note kk-eg-rkn ge-upd", role: "status" }, K.icon("arrow-rotate-right", 14), el("span", { text: t("ep.ord.newOrder") }),
        U.btn(t("ep.ord.show"), "link", () => ordShowNew(gid, tr))) : null;
      // ручной порядок — строкой внутри уровня, без окна (макет: gx-al --plain на поверхности, ko-al)
      const man = mode === "free" && tr.exits.length ? U.al("info", t("ep.ord.manualT"), t("ep.ord.manual", { m: tk("ep.method.", tr.method) }),
        { row: true, btns: [U.btn(t("ep.ord.back"), "tertiary", () => autoBack(gid, tr), { icon: "arrow-rotate-left" })] }) : null;
      if (man) { man.classList.add("kk-eg-man"); man.classList.add("ko-al"); }
      const list = el("ul", { class: "kk-eg-exits", "aria-label": tierLabel(tr, ti) });
      if (!tr.exits.length) list.append(el("li", { class: "kk-eg-empty", "data-ord-empty": tr.id, text: t("ep.tierEmpty") }));
      const head1 = tr.exits.length ? { rk, mode, tr, n: false } : null;   // n — у строк уровня есть число (подпись шапки — по ним)
      if (head1) heads.push(head1);
      // ряды сервера по строкам: номер ряда (−1 — вне рядов: ручной, «не участвуют», рядов нет; ряд один — тоже: его
      // причина в шапке); во внутренней группе с одним ключом на шаг рядов и меток нет.
      // Вариант Б (владелец 13.11: «P1 и P2 в ряд… выходы как будто внутри»): ряд — группой li.ko-grp — заголовок (метка
      // «Р1» и причина приглушённо) с x имени уровня, строки ряда — вложенным списком с отступом и линией слева; так же —
      // «Сняты сторожем · N», «Ждут первой проверки · N», «Не участвуют · N». Строки вне групп — тем же отступом
      const labs = !(ru && tr.exits.length < 2);
      const cells = sec.items.map((id, ei) => ordCell(rk, mode, id, ei, reserve));
      const ris = sec.items.map((id, ei) => { let ri = -1; if (labs && r0 && !one && !cells[ei].out) r0.rows.forEach((row, i) => { if (row.some((y) => y.id === id)) ri = i; }); return ri; });
      const rtts = sec.items.map((id) => { const r = rowOf(id); return r && typeof r.rttMs === "number" && r.rttMs > 0 ? r.rttMs : Infinity; });
      const bestMs = Math.min(...rtts.concat([Infinity]));
      // «не участвуют» автоуровня — тремя списками (доска r1): «Сняты сторожем · N» (причина, время, «Вернуть»), «Ждут
      // первой проверки · N», «Не участвуют · N» (сняты вручную, выключены); у ручного уровня — как было, одной строкой
      const okind = sec.items.map((id, ei) => (cells[ei].out && mode !== "free" ? (ru ? "out" : outKind(((rk.r && rk.r.out) || []).find((x) => x.id === id) || { id, why: "" })) : ""));
      const OUT_T = { taken: "ep.ord.taken", first: "ep.ord.firstT", own: "ep.ord.out", out: "ep.ord.out" };
      // «Измерить скорость всех» этого уровня: строки замера — «в очереди · N», «меряю…», итог или «не удалось»
      const q = ru ? null : sqFor(gid, tr), qLive = sqLive(q), qN = sqQueuedPos(q);
      const maxD = Math.max(1, ...sec.items.map((id) => { const r = rowOf(id); return r && r.speed && r.speed.mbps > 0 ? r.speed.mbps : 0; }));
      // замеры уровня старые — числа серым (один раз на уровень)
      const capOld = !!r0 && r0.by === "capacity" && !r0.nodata && !qLive && !!(capAge(gid, tr) || {}).old;
      let anyLab = false, grp = null;                     // grp — вложенный список открытой группы (ряд или «не участвуют»)
      const openGrp = (head) => { grp = el("ul", { class: "ko-grp__l" }); list.append(el("li", { class: "ko-grp" }, head, grp)); };
      sec.items.forEach((id, ei) => {
        const r = rowOf(id), c = cells[ei], ri = ris[ei], ok = okind[ei];
        if (ok && ok !== okind[ei - 1]) openGrp(el("div", { class: "kk-eg-outh", text: t(OUT_T[ok], { n: K.fmtInt(okind.filter((x) => x === ok).length) }) }));
        if (ri >= 0 && ris[ei - 1] !== ri) {
          // заголовок ряда: метка всегда, причина — если есть (у «По скорости» и «По весам» Р2 и ниже её нет)
          const why = rowWhy(tr, r0, ri, gid);
          // «По скорости» без замеров — рядом «Включить тест скорости», если тест группы выключен (макет П6 · 5, доска r1)
          const sp = (f.base.checks && f.base.checks.speed) || {};
          const toSp = why && !ri && r0 && r0.nodata && r0.by === "capacity" && !sp.enabled ? U.btn(t("ep.ord.spdOn"), "link", () => toSpeed(gid)) : null;
          openGrp(el("div", { class: "ko-why" }, el("span", { class: "ko-rk" + (reserve || ri ? " ko-rk--2" : ""),
            title: rankStatusTip(ri, reserve), text: rankStatus(ri, reserve) }),
            why ? el("span", { class: "ko-why__t", text: why }, toSp ? " " : null, toSp) : null));
        }
        if (ri < 0 && !ok) grp = null;                    // вне рядов и не «не участвует» — строкой самого уровня
        const host = grp || list;
        // метка у строки — место в ручном порядке; иначе скрыта (читается экранным диктором: ряд — в заголовке группы)
        const labOn = labs && mode === "free" && !!c.tag && c.tag !== "—";
        anyLab = anyLab || labOn;
        const was = wasOf(gid, ti, id, c.tag, mode, rk, ei, reserve);
        let v = ru ? null : ordVal(rk, mode, id, c, r, bestMs);
        // причина словами на месте полоски и числа (доска r1, ge-st): «не участвует» автоуровня и строки очереди
        let st = null;
        const qi = q ? sqItem(q, id) : null;
        if (ok && !ru) st = outReason(ok, id, r, gid);
        else if (qi && qLive && (qi.state === "queued" || qi.state === "wait")) st = { text: t("ep.ord.runQ", { n: K.fmtInt(qN[id] || 1) }), icon: "hourglass" };
        else if (qi && v && qLive && qi.state === "run") {
          const d = Number(qi.mbps) || 0;
          v = { bar: Math.min(1, d / maxD), mute: false, num: t(qi.phase === "up" ? "ep.ord.runNowUp" : "ep.ord.runNow", { d: K.fmtInt(Math.round(d)) }), txt: true, live: id };
        } else if (qi && v && qi.state === "done" && qLive && typeof qi.down === "number") v = Object.assign({}, v, { num: spdText(qi.down, { speed: { up: typeof qi.up === "number" ? qi.up : null, upShort: qi.up_short === true } }), txt: true, usual: "" });
        else if (qi && v && qi.state === "failed" && (qLive || sqRecent(q))) v = Object.assign({}, v, { num: t("ep.ord.runFail", { why: qi.why_text || tk("ep.ord.why.", qi.why) }) + (typeof v.bar === "number" ? " · ≈ " + K.fmtInt(Math.round(v.bar * 100)) + "%" : ""), txt: true, warn: true, usual: "" });
        // фишка вместо полоски и числа: рядов нет, а выход не работает — его состояние (ухудшен — коротко); у ручного
        // уровня — причина «не участвует»; во внутренней группе — колонка «Состояние», как была
        const oc = c.out ? (rk.r.out.find((x) => x.id === id) || {}).why : "";
        const chip = st ? null : ru ? (r ? stateChip(r) : U.chip(t("ep.st.unknown"), "default"))
          : c.out ? U.chip(oc === "degraded" ? t("ep.st.degraded") : oc === "off" ? t("ep.ord.st.down") : oc === "standby" ? t("ep.ord.st.standby") : c.out, OUT_TONE[oc] || "default")
          : r && r.pstate && r.pstate !== "ok" && rk.st !== "ok" ? stateChip(r) : null;
        if (c.out && chip && chip.setAttribute) chip.setAttribute("title", c.out);
        const upL = t("ep.upName", { name: exitName(id) }), dnL = t("ep.downName", { name: exitName(id) });
        const up = U.btn("", "ghost", () => ordArrow(gid, id, -1, upL), { icon: "arrow-up-from-line", tip: t("ep.up"), aria: upL });
        const dn = U.btn("", "ghost", () => ordArrow(gid, id, 1, dnL), { icon: "arrow-down-to-line", tip: t("ep.down"), aria: dnL });
        up.disabled = !canIn(id, -1); dn.disabled = !canIn(id, 1);
        const grip = Kit.orderGrip({ key: id, name: exitName(id), dis: mode === "locked", tip: t("ep.ord.locked"), pressed: lifted === id });
        const wt = tr.method === "weights" ? numIn(tr.weights[id] || 1, 1, 100, t("ep.weightOf", { name: exitName(id) }), (v) => { if (v !== null) { tr.weights[id] = v; changed(gid); } }) : null;
        // поле «Уровень» у строки убрано (владелец 13.11): в другой уровень — «Перенести в уровень…» здесь и ручкой
        const more = U.menu([{ label: t("ep.details"), on: () => openExit(id) },
          { label: t("ep.editExit"), on: () => editExitDialog(id) },
          g.tiers.length > 1 || g.tiers.length < MAX_TIERS ? { label: t("ep.tierMove"), on: () => tierDialog(gid, id) } : null,
          { label: t("ep.moveTo"), on: () => moveDialog(id) }, { label: t("ep.removeFrom"), on: () => removeDialog(id, gid) }].filter(Boolean), { label: exitName(id) });
        // под именем — бейдж IPv4/IPv6 (q31) и тип (если имя не он сам); где выход (Н-129) — колонкой «Нода» (nodeCell)
        const kd = r ? kindText(r) : "", desc = [was ? t("ep.ord.was", { x: was }) : "", kd && kd !== ((r && r.nameShort) || exitName(id)) ? kd : ""]
          .filter(Boolean).join(" · ");
        const famChip = typeof ipBadge === "function" ? ipBadge(r) : null;
        const showFlt = !ru && !!(r && r.filtered && r.role !== "ru" && r.enabled !== false && r.state === "alive");
        let fltChip = null;
        if (showFlt) {
          fltChip = U.chip(t("ep.filtered"), "warning", { nodot: true, tip: t("ep.why.filtered") });
          fltChip.classList.add("kk-exip");
        }
        const descTitle = [ipWord(r), showFlt ? t("ep.why.filtered") : "", desc].filter(Boolean).join(" · ");
        const ms = c.ms ? c.ms.text : r && r.rttMs !== null && r.rttMs !== undefined ? t("ep.ms", { n: K.fmtInt(r.rttMs) }) : "—";
        const stale = (rk.st === "none" && mode === "ranked" && tr.exits.length > 1) || capOld;
        const cls = "kk-eg-exit" + (c.out ? " is-out" : "") + (stale ? " is-stale" : "") + (lifted === id ? " is-lifted" : "")
          + (was ? " is-dirty" : "") + (labOn ? " ko-lab" : "") + (chip || st ? " ko-chip" : "");
        // «Вернуть» снятого сторожем или вручную — подтверждение на месте, строкой под выходом (li.ge-ca; Kit.confirmAction)
        const back = st && st.back ? backAction(gid, tr, ti, id, r) : null;
        if (head1 && !((chip || st) && !ru)) head1.n = true;
        const num = el("span", { class: "kk-eg-rtt" + (v && v.txt ? " ge-txt" : " gx-mono") + (v && v.warn ? " ge-warn" : ""), "data-sq-live": v && v.live ? v.live : null,
          title: (v ? v.tip : c.ms && c.ms.tip) || null, text: v ? v.num : ms });
        host.append(el("li", { class: cls, "data-hold-row": "eg:" + id, "data-ord-row": id },
          // метка ряда или места — первой (колонка меток макета), за ней ручка и ↑↓
          el("span", { class: "kk-eg-ord" }, el("span", { class: "kk-eg-rk" + (labOn ? "" : " gx-vh"), title: c.tip || null, text: c.tag || "" }), grip, up, dn),
          el("button", { type: "button", class: "kk-eg-exit__n", onclick: () => openExit(id) }, el("b", { text: (r && r.nameShort) || exitName(id), title: exitName(id) }),
            (famChip || fltChip) ? el("span", { class: "gx-desc", title: descTitle || null }, famChip, famChip && fltChip ? " " : null, fltChip, desc ? " " + desc : null)
              : el("span", { class: "gx-desc", title: descTitle || null, text: desc })),
          nodeCell(r), v && !chip && !st ? ordBar(v) : null,
          // отклик и устройства на выходе (РФ-группы Ш1: по «Устройств» видно, как разложены устройства) — две колонки
          // на компьютере, одной строкой под именем в узкой части (kk-eg-nums: display contents / flex; не kk-eg-num —
          // это класс полей чисел форм условия и квоты: display contents прятал их, владелец 29.10). В автоуровне с
          // «Лучшим откликом» — число, по которому выбирает сервер (медиана последних 10 замеров, PLAN-order вопрос 6)
          // Ш6: число — колонкой «Отклик» / «Вес · доля» / «Доля» после полоски; вес — полем в той же колонке перед долей;
          // у строки с фишкой или причиной числа нет (они — на месте полоски и числа); «обычно N мс» — мелко под числом
          el("span", { class: "kk-eg-nums" },
            st ? el("span", { class: "kk-eg-st" }, el("span", { class: "ge-st" + (st.tone ? " ge-st--" + st.tone : ""), title: st.text }, st.icon ? K.icon(st.icon, 14) : null, el("span", { text: st.text }))) : null,
            chip ? el("span", { class: "kk-eg-st" }, chip) : null, (chip || st) && !ru ? null : el("span", { class: "ko-num" + (v && v.usual ? " ge-num2" : "") },
            wt ? el("label", { class: "kk-eg-w" }, el("span", { text: t("ep.weight") }), wt) : null,
            // вес есть, а доли нет (рядов нет или правка до «Сохранить») — только поле: мс после веса читалось бы как доля
            wt && v && v.bar === null ? null : num, v && v.usual ? el("span", { class: "ge-usual", text: v.usual }) : null),
            back ? el("span", { class: "kk-eg-dev ge-back" }, back.el)
              : el("span", { class: "kk-eg-dev" + (rgUpdOf(gid, id) ? " kk-rg-upd" : ""), title: t("ep.devOnExit"), text: r && typeof r.devices === "number" ? K.tn("ep.devicesN", r.devices) : "—" })),
          more));
        if (back) host.append(back.host);
      });
      const capCls = !ru && r0 && r0.by === "capacity" ? " ge-cap" : "";
      if (capCls && box.classList) box.classList.add("ge-capg");          // колонки «По скорости» шире — у всех уровней группы (одна сетка)
      secs.push(el("div", { class: "kk-eg-tier" + capCls + (ru ? " is-ru" : "") + (mode === "free" ? " ko-man" : "") + (anyLab ? " ko-hasrk" : "") + (lifted === "@" + tr.id ? " is-lifted" : ""),
        "data-ord-sec": tr.id, "data-sq-max": qLive ? String(Math.round(maxD)) : null }, head,
        // нет рядов (сервер молчит, правка до «Сохранить», к норме) — строкой под шапкой (ko-note), со значком
        note ? el("p", { class: "ko-note kk-eg-rkn", role: "status" }, K.icon(rk.st === "none" && mode === "ranked" ? "triangle-exclamation" : "circle-info", 14), el("span", { text: note })) : null,
        upd, ru ? null : sqAsk(gid, tr), man, laterHint(gid, tr), list));
    });
    if (heads.length) box.append(colHead(ru, heads));
    secs.forEach((x) => box.append(x));
    const addWhy = unsavedWhy(gid);
    // у российской — «Добавить ключ в «<группа>»» (окно ключа с этой группой, REV-plan С-3); «Добавить выход…» (перенос
    // из другой группы) у неё не нужен: перенос — «Перенести в группу…» в «⋯» ключа
    const add = ru ? U.btn(t("ep.ru.addKeyTo", { g: groupLabel(gid) }), "tertiary", () => addKey(gid), { icon: "plus" }) : U.btn(t("ep.addExit"), "tertiary", () => addExitDialog(gid), { icon: "plus" });
    add.disabled = !!addWhy;
    if (addWhy) add.title = addWhy;
    add.dataset.egAdd = gid;
    // в группе не больше MAX_TIERS уровней (policy.MAX_TIERS, ошибка ядра ep.err.tiers_many): 11-й не добавить
    const full = g.tiers.length >= MAX_TIERS;
    const addTier = U.btn(t("ep.addTier"), "tertiary", () => { if (g.tiers.length >= MAX_TIERS) return; g.tiers.push({ id: newTierId(g), name: "", exits: [], method: "even", weights: {}, tolerance_ms: 30, tolerance_pct: 20 }); edited(gid); }, { icon: "plus" });
    addTier.disabled = full;
    if (full) addTier.title = t("ep.tiersMax", { n: MAX_TIERS });
    // «Разложить по протоколу» (№30) с 3.3.7.21 — шаблоны «Расстановки выходов» над уровнями (layoutBlock: «Скрытность»
    // и «IPv6, затем IPv4» раскладывают по протоколу на сервере)
    // data-ord-foot — нижняя граница списка уровней для перетаскивания: ниже — «сюда нельзя» (REV-order С-1)
    box.append(el("div", { class: "kk-eg-acts", "data-ord-foot": "" }, addTier, add,
      addWhy ? el("span", { class: "gx-hint", text: addWhy }) : null, full ? el("span", { class: "gx-hint", text: t("ep.tiersMax", { n: MAX_TIERS }) }) : null));
    // перетаскивание (мышь, перо, палец) и клавиатура — Kit.orderList (PLAN-order Ш4) над теми же ходами, что стрелки
    if (Kit.orderList) Kit.orderList({ root: box, key: "eg:" + gid, model: () => ordModel(gid), max: MAX_TIERS, newId: () => newTierId(forms[gid].draft),
      name: (key) => (key.charAt(0) === "@" ? tierLabel(g.tiers.find((x) => "@" + x.id === key) || {}, g.tiers.findIndex((x) => "@" + x.id === key)) : exitName(key)),
      where: (m, at) => where(at.s), tip: (m, from, to, hit) => ordTip(gid, m, from, to, hit),
      onMove: (from, to, how) => { ordMove(gid, from, to, how); if (how === "key") focusIn(forms[gid].card, '[data-ord-grip="' + CSS.escape(Kit.orderLifted("eg:" + gid) || "") + '"]'); },
      snapshot: () => ({ tiers: copy(forms[gid].draft.tiers), nt: forms[gid].draft.new_exits_tier }),
      restore: (s) => { if (!s || !forms[gid]) return; const key = document.activeElement && document.activeElement.getAttribute ? document.activeElement.getAttribute("data-ord-grip") : null;
        forms[gid].draft.tiers = s.tiers; forms[gid].draft.new_exits_tier = s.nt; edited(gid); if (key) focusIn(forms[gid].card, '[data-ord-grip="' + CSS.escape(key) + '"]'); } });
    return box;
  }
  function newTierId(g) { let i = g.tiers.length + 1; while (g.tiers.some((x) => x.id === "t" + i)) i++; return "t" + i; }
  function moveTo(gid, id, ti) {
    const g = forms[gid].draft;
    g.tiers.forEach((tr) => { tr.exits = tr.exits.filter((x) => x !== id); });
    g.tiers[ti].exits.push(id);
    edited(gid);
  }
  // «Перенести в уровень…» из «⋯» строки и из детали выхода (q19 #137511): уровни группы списком + «+ Новый уровень»
  // (tier: "new"). Если в группе нет несохранённых правок — сразу через POST /api/gw/exits/<id>/move без group (с ?dry=1);
  // если форма группы уже редактируется — правит черновик группы, чтобы не потерять правки.
  function tierDialog(gid, id) {
    const f = forms[gid], g = (f && f.draft) || groupOf(gid);
    const from = g ? g.tiers.findIndex((x) => x.exits.indexOf(id) >= 0) : -1;
    if (from < 0 || !g) return;
    const canNew = g.tiers.length < MAX_TIERS;
    if (g.tiers.length < 2 && !canNew) return;
    const inDraft = !!(f && (typeof dirtyOf !== "function" || dirtyOf(gid) || typeof track !== "function"));
    const st = { to: "" };
    const choices = g.tiers.map((x, i) => ({ v: x.id, title: x.name ? t("ep.tierHead", { n: i + 1, name: x.name }) : t("ep.tierN", { n: i + 1 }),
      desc: i === from ? t("ep.tierMoveHere") : x.exits.length ? K.tn("ep.exitsN", x.exits.length) : t("ep.tierEmpty"), dis: i === from }));
    if (canNew) choices.push({ v: "new", title: t("ep.tierMoveNew"), desc: t("ep.tierMoveNewD"), dis: false });
    const btns = [];
    const list = U.radio(choices.map((c) => ({ title: c.title, desc: c.desc, dis: c.dis })), { aria: t("ep.tierMove") });
    if (inDraft) {
      const go = U.btn(t("ep.moveBtn"), "primary", () => {
        const ff = forms[gid];
        d.close();
        if (!ff || !st.to) return;
        const tiers = ff.draft.tiers || [];
        if (!tiers.some((x) => x.exits.indexOf(id) >= 0)) return;
        let ti = -1;
        if (st.to === "new") {
          if (tiers.length >= MAX_TIERS) return;
          tiers.push({ id: newTierId(ff.draft), name: "", exits: [], method: "even", weights: {}, tolerance_ms: 30, tolerance_pct: 20 });
          ti = tiers.length - 1;
        } else ti = tiers.findIndex((x) => x.id === st.to);
        if (ti < 0) return;
        moveTo(gid, id, ti);
        focusIn(ff.card, '[data-ord-grip="' + CSS.escape(id) + '"]');
      }, { md: true });
      go.disabled = true; // U.btn с dis:true не назначает обработчик нажатия.
      Array.from(list.children).forEach((b, i) => {
        btns.push(b);
        b.addEventListener("click", () => {
          if (choices[i].dis) return;
          st.to = choices[i].v; go.disabled = false;
          btns.forEach((x) => x.setAttribute("aria-checked", String(x === b)));
        });
      });
      const d = K.openDialog({ icon: "split", size: "480px", title: t("ep.tierMoveTitle", { name: exitName(id) }), blocks: [list] });
      d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), go]);
      return;
    }
    const fromId = g.tiers[from].id;
    const ca = track(Kit.confirmAction({ label: t("ep.moveBtn"), anywayLabel: t("ep.moveBtnLow"), md: true, kind: "primary",
      dis: () => (!st.to ? t("ep.tierMove") : unsavedWhy(gid) || exUnsaved(id)), readRev, reread,
      dry: () => K.API.exits.move(id, { tier: st.to }, true),
      run: (rev) => withConsent((b) => K.API.exits.move(id, b), { tier: st.to, rev }),
      applied: movedTo(id, gid, () => st.to, fromId),
      impact: impact([t("ep.pinsMove")]),
      onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok" || how === "applied") { d.close(); fresh.then(() => K.toast(t("ep.tierMoved", { name: exitName(id) }), movedText(how), "success")); } } }));
    Array.from(list.children).forEach((b, i) => {
      btns.push(b);
      b.addEventListener("click", () => {
        if (choices[i].dis) return;
        st.to = choices[i].v;
        btns.forEach((x) => x.setAttribute("aria-checked", String(x === b)));
        ca.refresh();
      });
    });
    const d = K.openDialog({ icon: "split", size: "480px", title: t("ep.tierMoveTitle", { name: exitName(id) }), blocks: [list, ca.el],
      onClose: () => actionsLive.delete(ca) });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
  }
  // q19 (#138198): правка адреса/порта или ключа выхода на месте (PUT /api/gw/exits/<id>/edit)
  function splitAddr(addr) {
    const s = String(addr || "").trim();
    if (!s) return { host: "", port: "" };
    const m6 = /^\[([^\]]+)\]:(\d{1,5})$/.exec(s);
    if (m6) return { host: m6[1], port: m6[2] };
    const idx = s.lastIndexOf(":");
    if (idx > 0 && s.indexOf(":") === idx && /^\d{1,5}$/.test(s.slice(idx + 1))) return { host: s.slice(0, idx), port: s.slice(idx + 1) };
    return { host: s, port: "" };
  }
  function editExitDialog(id) {
    const r = rowOf(id);
    if (!r) return;
    const init = splitAddr(r.addr || r.host || "");
    const st = { mode: "addr", host: SM() ? "" : init.host, port: init.port, udp: r.udp };
    const socks = r.proto === "socks5", proxy = socks || r.proto === "http";
    const hostIn = U.input({ value: st.host, max: 255, aria: t("ep.editHost"), ph: t("ep.editHostPh") });
    const portIn = U.input({ value: st.port, max: 5, aria: t("ep.editPort"), ph: t("ep.editPortPh"), type: "number", num: true, im: "numeric" });
    portIn.min = "1"; portIn.max = "65535";
    const keyIn = el("textarea", { class: "gx-input", rows: "4", "aria-label": t("ep.editKey"), placeholder: t("ep.editKeyPh"), autocomplete: "off", spellcheck: "false" });
    // При замене ключа даже прежний VPN-выход может получить ссылку прокси с логином и паролем.
    if (proxy) keyIn.placeholder = t("ep.proxyKeyPh");
    keyIn.setAttribute("autocapitalize", "off");
    keyIn.setAttribute("autocorrect", "off");
    if (window.KaskadStream && window.KaskadStream.privateField) keyIn._sec = window.KaskadStream.privateField(keyIn, { what: t("ep.editKey") });
    else keyIn.setAttribute("class", "gx-input ks-sectext");
    const portField = U.field(t("ep.editPort"), portIn, { hint: "" });
    const addrBox = el("div", { class: "kk-stack" },
      U.field(t("ep.editHost"), hostIn),
      portField);
    const udpBox = el("div");
    const udpSwitch = () => udpBox.replaceChildren(U.sw(t("ep.proxyUdp"), t("ep.proxyUdpHint"), st.udp,
      (on) => { st.udp = on; udpSwitch(); ca.refresh(); }, { last: true }));
    if (socks) { udpSwitch(); addrBox.append(udpBox); }
    const keyBox = el("div", { class: "kk-stack kk-proxy", hidden: true },
      U.field(t("ep.editKey"), keyIn, { hint: t("ep.editKeyHint") }));
    const errOf = () => {
      if (st.mode === "key") return keyIn.value.trim() ? "" : t("ep.editNeedField");
      const h = hostIn.value.trim(), p = portIn.value.trim();
      if (p) {
        const n = Number(p);
        if (!/^\d+$/.test(p) || !Number.isInteger(n) || n < 1 || n > 65535) return t("ep.editBadPort");
      }
      return h || p || (socks && st.udp !== r.udp) ? "" : t("ep.editNeedField");
    };
    const bodyOf = () => {
      if (errOf()) return null;
      if (st.mode === "key") return { raw_key: keyIn.value.trim() };
      const b = {}, h = hostIn.value.trim(), p = portIn.value.trim();
      if (socks && st.udp !== r.udp) b.udp = st.udp;
      if (h && (b.udp === undefined || h !== init.host)) b.host = h;
      if (p && (b.udp === undefined || p !== init.port)) b.port = Number(p);
      return b;
    };
    const syncPortHint = () => {
      const bad = st.mode === "addr" && errOf() === t("ep.editBadPort");
      if (portField && portField._hint) portField._hint.textContent = bad ? t("ep.editBadPort") : "";
      if (portIn && portIn.setAttribute) portIn.setAttribute("aria-invalid", bad ? "true" : "false");
    };
    const segHost = el("div");
    const drawSeg = () => {
      segHost.replaceChildren(U.seg([
        { label: t("ep.editModeAddr"), on: st.mode === "addr", pick: () => { st.mode = "addr"; addrBox.hidden = false; keyBox.hidden = true; drawSeg(); syncPortHint(); ca.refresh(); } },
        { label: t("ep.editModeKey"), on: st.mode === "key", pick: () => { st.mode = "key"; addrBox.hidden = true; keyBox.hidden = false; drawSeg(); syncPortHint(); ca.refresh(); } },
      ], { full: true, aria: t("ep.editExit") }));
    };
    const clearSecret = () => { if (keyIn.value) { keyIn.value = ""; keyIn.dispatchEvent(new Event("input")); } };
    const ca = track(Kit.confirmAction({ label: t("ep.editSave"), anywayLabel: t("ep.editSaveLow"), md: true, kind: "primary",
      dis: () => (unsavedWhy(r.group) || exUnsaved(id) || errOf()), readRev, reread,
      dry: () => { const e = errOf(); return e ? Promise.reject(new Error(e)) : exitEditReq(id, bodyOf(), true); },
      run: (rev) => { const e = errOf(); return e ? Promise.reject(new Error(e)) : exitEditReq(id, Object.assign({}, bodyOf(), { rev }), false); },
      applied: () => K.load("exits").then(() => {
        const cur = rowOf(id);
        if (!cur) return true;
        const b = bodyOf();
        if (!b || (b.udp !== undefined && cur.udp !== b.udp)) return false;
        if (b.host || b.port || b.udp !== undefined) {
          const sp = splitAddr(cur.addr || cur.host || "");
          return (!b.host || sp.host === b.host) && (!b.port || sp.port === String(b.port));
        }
        return false;
      }),
      impact: impact([]),
      onDone: (res, how) => {
        clearSecret();
        const fresh = Promise.resolve(reread());
        if (how === "ok" || how === "applied") {
          const nextId = (res && res.id) || id;
          const wasOpen = !!(sheet && exForm && exForm.id === id);
          d.close();
          fresh.then(() => {
            K.toast(t("ep.editDone", { name: r.name }), movedText(how), "success");
            if (wasOpen && nextId !== id) openExit(nextId);
          });
        }
      } }));
    [hostIn, portIn, keyIn].forEach((inp) => inp.addEventListener("input", () => { syncPortHint(); ca.refresh(); }));
    syncPortHint();
    drawSeg();
    const d = K.openDialog({ icon: "pencil", size: "520px", title: t("ep.editExitTitle", { name: r.name }), sub: t("ep.editExitSub"),
      blocks: [segHost, addrBox, keyBox, ca.el],
      onClose: () => { clearSecret(); actionsLive.delete(ca); } });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
    setTimeout(() => hostIn.focus(), 30);
  }
  function tierRename(gid, ti) {
    const g = forms[gid].draft, tr = g.tiers[ti];
    const inp = U.input({ value: tr.name || "", max: 32, aria: t("ep.tierRename"), ph: t("ep.tierN", { n: ti + 1 }) });
    const d = K.openDialog({ title: t("ep.tierRename"), blocks: [U.field(t("ep.tierNameL"), inp, { hint: t("ep.tierNameHint") })] });
    const ok = () => { tr.name = inp.value.trim(); d.close(); edited(gid); };
    inp.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); ok(); } });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), U.btn(t("ep.apply"), "primary", ok, { md: true })]);
    setTimeout(() => inp.focus(), 30);
  }

  // Второй уровень группы (UI-A2, UX-аудит 20.10 «Группы»): «Поведение» и «Проверки» — свёрнуты строкой, раскрытие
  // помнит MORE_OPEN. Неверный «Свой интервал» (Сохранить неактивна) — второй уровень раскрыт и не сворачивается:
  // ошибку не спрятать, а пересборка показала бы в поле 60 вместо набранного
  function moreBlock(gid) {
    const g = forms[gid].draft, id = "eg-m-" + gid;
    const bad = !freqValid(g), isOpen = !!MORE_OPEN[gid] || bad;
    const b = el("button", { type: "button", class: "kk-eg-more__tog", "data-eg-more": gid, "aria-expanded": String(isOpen), "aria-controls": id, "aria-disabled": bad ? "true" : null },
      el("span", { class: "kk-eg-more__t" }, el("span", { class: "kk-eg-h3", text: t("ep.moreT") }), el("span", { class: "gx-desc", text: t("ep.moreD") })),
      el("span", { class: "kk-eg-chev", "aria-hidden": "true" }, K.icon("chevron-down", 16)));
    b.addEventListener("click", () => { if (!freqValid(g)) return; MORE_OPEN[gid] = !isOpen; renderCard(gid); focusIn(forms[gid] && forms[gid].card, ".kk-eg-more__tog"); });
    return el("div", { class: "kk-eg-more" + (isOpen ? " is-open" : ""), "data-hold-row": "egm:" + gid }, b,
      isOpen ? el("div", { class: "kk-eg-more__b", id }, behaviourBlock(gid), checksBlock(gid)) : el("div", { class: "kk-eg-more__b", id, hidden: true }));
  }
  // «Тест скорости» у ряда «Поровну — нет теста скорости» (макет П6 · 5, REV-order П-5): раскрыть «Ещё» группы и встать
  // на переключатель «Тест скорости группы»
  function toSpeed(gid) {
    MORE_OPEN[gid] = true;
    renderCard(gid);
    const card = forms[gid] && forms[gid].card, b = card && card.querySelector ? card.querySelector("[data-eg-speed]") : null;
    if (!b) return;
    try { b.scrollIntoView({ block: "center" }); b.focus({ preventScroll: true }); } catch (e) { /* узел ушёл */ }
  }
  // «Что будет при наборе …» (№30, макет it1 Д3 Г2): у «Стандарта» и «Своего» — три сценария (Своему за основу —
  // «Стандарт»), у «Экономно», «Строго», «Как раньше» и «Дом» — их строка; справа в шапке — как часто проверки
  const SCN_ROWS = [["xmark", "ep.scn.downW", "ep.scn.downX"], ["arrow-rotate-right", "ep.scn.flapW", "ep.scn.flapX"], ["gauge", "ep.scn.slowW", "ep.scn.slowX"]];
  function scnBlock(g) {
    const pr = g.preset || "custom", rowsOn = pr === "standard" || pr === "custom";
    const p = freqS(g.checks && g.checks.freq);
    const s = p ? t("ep.scn.every", { n: K.fmtInt(p) }) : t("ep.scn.lazy");
    return el("div", { class: "kk-scn" },
      el("div", { class: "kk-scn__h" }, el("span", { class: "kk-scn__t", text: has("ep.scn.t." + pr) ? t("ep.scn.t." + pr) : t("ep.scn.t.custom") }), el("span", { class: "kk-scn__s", text: s })),
      ...(rowsOn ? SCN_ROWS.map((x) => el("div", { class: "kk-scn__r" }, el("span", { class: "kk-scn__ic", "aria-hidden": "true" }, K.icon(x[0], 14)),
        el("span", { class: "kk-scn__w", text: t(x[1]) }), el("span", { class: "kk-scn__a", "aria-hidden": "true", text: "→" }), el("span", { class: "kk-scn__x", text: t(x[2]) })))
        : [el("p", { class: "kk-scn__line", text: has("ep.scn.line." + pr) ? t("ep.scn.line." + pr) : "" })]));
  }
  // «Поведение» (пачка А п. 3, владелец 28.10 «да»; макет it1 Д3 Г2): на виду — три переключателя макета (уводить с
  // ухудшенного, возврат, нестабильный — в запас), у российской группы ещё ночная перекладка (REV-plan С-1, вариант а:
  // только она раскладывает уже подключённые устройства по ключам уровня); редкие — под «Ещё»: ночная перекладка
  // (зарубежные), обрыв соединений, «По соединениям» («Основная»), куда встают новые и перенесённые выходы. «Ещё»
  // раскрыто само, если там что-то включено или выбрано не по умолчанию — включённое не прячется
  const RARE_OPEN = Object.create(null);
  const rareOn = (g, ru) => (!ru && !!(g.night_rebalance && g.night_rebalance.enabled)) || !!g.drop_on_degrade || !!g.per_connection || (g.new_exits_tier || "last") !== "last";
  // «Куда встают новые и перенесённые»: на последний уровень (у российской — каждый новый ключ своим уровнем, как
  // policy.new_tier), на первый или в выбранный уровень; действует и на «Перенести в группу», и на «Удалить группу →
  // выходы туда» (policy_ops: P.new_tier)
  function newTierRow(gid) {
    const g = forms[gid].draft, ru = (g.role || "abroad") === "ru";
    const cur = g.new_exits_tier || "last";
    const items = [{ v: "last", l: t(ru ? "ep.newTier.lastRu" : "ep.newTier.last") }, { v: "first", l: t("ep.newTier.first") }]
      .concat(g.tiers.map((tr, i) => ({ v: tr.id, l: tierLabel(tr, i) })));
    const sel = U.select(items, items.some((x) => x.v === cur) ? cur : "last", (v) => { g.new_exits_tier = v; changed(gid); }, { aria: t(ru ? "ep.newTierRu" : "ep.newTier") });
    return el("div", { class: "kk-eg-row kk-eg-nt", "data-eg-nt": gid }, el("span", { class: "kk-eg-l", text: t(ru ? "ep.newTierRu" : "ep.newTier") }), sel,
      el("span", { class: "gx-hint", text: t(ru ? "ep.newTierDRu" : "ep.newTierD") }));
  }
  function behaviourBlock(gid) {
    const g = forms[gid].draft, ru = (g.role || "abroad") === "ru";
    const set = (fn) => (v) => { fn(v); touchPreset(g); changed(gid); };
    const hold = numIn(g.return_to_primary.hold_min, 1, 120, t("ep.returnMin"), (v) => { if (v !== null) g.return_to_primary.hold_min = v; touchPreset(g); changed(gid); });
    const at = U.input({ value: g.night_rebalance.at, type: "time", aria: t("ep.nightAt") });
    at.addEventListener("input", () => { if (/^([01]\d|2[0-3]):[0-5]\d$/.test(at.value)) { g.night_rebalance.at = at.value; touchPreset(g); changed(gid); } });
    const night = el("div", { class: "kk-eg-swrow" }, swLive(t("ep.night"), t(ru ? "ep.nightDRu" : "ep.nightD"), () => g.night_rebalance.enabled, set((v) => { g.night_rebalance.enabled = v; })), at);
    const rare = [ru ? null : night, swLive(t("ep.drop"), t("ep.dropD"), () => g.drop_on_degrade, set((v) => { g.drop_on_degrade = v; })),
      // «По соединениям» — только у «Основной» (ядро: policy.validate ep.err.per_connection_main)
      gid === "main" ? swLive(t("ep.perConn"), t("ep.perConnD"), () => !!g.per_connection, (v) => { g.per_connection = v; changed(gid); }) : null,
      newTierRow(gid)].filter(Boolean);
    const isOpen = RARE_OPEN[gid] !== undefined ? RARE_OPEN[gid] : rareOn(forms[gid].base, ru) || rareOn(g, ru);
    const id = "eg-r-" + gid;
    const tog = el("button", { type: "button", class: "kk-eg-rare__tog", "data-eg-rare": gid, "aria-expanded": String(isOpen), "aria-controls": id },
      el("span", { class: "kk-eg-rare__t" }, el("b", { text: t("ep.rareT") }), el("span", { class: "gx-desc", text: t(ru ? "ep.rareDRu" : gid === "main" ? "ep.rareDMain" : "ep.rareD") })),
      el("span", { class: "kk-eg-chev", "aria-hidden": "true" }, K.icon("chevron-down", 14)));
    tog.addEventListener("click", () => { RARE_OPEN[gid] = !isOpen; renderCard(gid); focusIn(forms[gid] && forms[gid].card, '[data-eg-rare="' + CSS.escape(gid) + '"]'); });
    return el("div", { class: "kk-eg-blk" }, scnBlock(g), sub(t("ep.behaviour"), ""),
      swLive(t("ep.evict"), t("ep.evictD"), () => g.evict_degraded, set((v) => { g.evict_degraded = v; })),
      el("div", { class: "kk-eg-swrow" }, swLive(t("ep.return"), t("ep.returnD", { n: K.fmtInt(g.return_to_primary.hold_min || 10) }), () => g.return_to_primary.enabled, set((v) => { g.return_to_primary.enabled = v; })), el("label", { class: "kk-eg-w" }, el("span", { text: t("ep.minutes") }), hold)),
      ru ? night : null,
      swLive(t("ep.flap"), t("ep.flapD"), () => g.flap_standby, set((v) => { g.flap_standby = v; }), { last: true }),
      el("div", { class: "kk-eg-rare" + (isOpen ? " is-open" : ""), "data-hold-row": "egq:" + gid }, tog,
        el("div", { class: "kk-eg-rare__b", id, hidden: !isOpen }, ...rare)));
  }
  // период проверок группы, с (§3.2): «Лениво» — null (по трафику); для пересчёта «≈ МБ проб» и «реакции на отказ»
  const freqS = (fr) => (!fr || fr.mode === "lazy" ? null : fr.mode === "custom" ? Number(fr.every_s) || null : FREQ_P[fr.mode] || null);
  function checksBlock(gid) {
    const f = forms[gid], g = f.draft, c = g.checks;
    const every = numIn(c.freq.every_s || 60, 10, 600, t("ep.freqCustomS"), (v) => { c.freq.every_s = v; touchPreset(g); hints(); changed(gid); });
    const everyBox = el("label", { class: "kk-eg-w", hidden: c.freq.mode !== "custom" }, el("span", { text: t("ep.freqCustomS") }), every);
    const restart = el("div", { class: "gx-hint", role: "status" });
    const note = () => { restart.textContent = freqChanged(f) ? t("ep.xrayRestart") : ""; };
    const freq = radioLive(FREQ.map((x) => ({ v: x[0], title: t("ep.freq." + x[0]), desc: x[0] === "custom" ? "" : t("ep.freqD." + x[0]) })), () => c.freq.mode,
      (v) => { c.freq = { mode: v, every_s: v === "custom" ? Number(every.value) || 60 : null }; everyBox.hidden = v !== "custom"; touchPreset(g); note(); hints(); changed(gid); }, { aria: t("ep.freq") });
    freq.classList.add("kk-eg-freq");
    note();
    // «≈ МБ проб в сутки на выход» (сервер, при сохранённой частоте — пересчёт по новой), «реакция на отказ ≈ …» и строка
    // общей проверки xray — по черновику, при каждой смене частоты (SE §7.1, §3.2; REV-s1-t8-a П-2)
    const ids = [].concat(...g.tiers.map((tr) => tr.exits));
    const r0 = rows().find((r) => ids.indexOf(r.id) >= 0);
    const hasXray = ids.some((id) => { const r = rowOf(id); return r && r.kind !== "awg" && !r.wg; });
    const freqHint = el("div", { class: "gx-hint" });
    const obsHint = el("div", { class: "gx-hint" });
    const hints = () => {
      const now = freqS(c.freq), was = freqS(f.base.checks.freq);
      let mb = "";
      if (r0 && r0.probeMbDay !== null) {
        if (same(c.freq, f.base.checks.freq)) mb = t("ep.probeExit", { n: K.fmtNum1(r0.probeMbDay) });
        else if (now && was) mb = t("ep.probeExit", { n: K.fmtNum1(r0.probeMbDay * was / now) });
      }
      // «Лениво»: выход без трафика проверяется раз в LAZY_WAKE_MIN мин (collect.LAZY_WAKE_S) — реакция до минут (T-q Н-lazy)
      // сроки отказа — только в сценариях «Поведения» (круг 1: «≈ 3P» расходился с ядром); у «Лениво» — его строка
      const react = c.freq.mode === "lazy" ? t("ep.reactLazy", { n: LAZY_WAKE_MIN + 1, w: LAZY_WAKE_MIN }) : "";
      freqHint.textContent = [mb, react].filter(Boolean).join(" · ");
      const obs = hasXray ? obsLineOf(g) : null;
      obsHint.textContent = obs ? t("ep.obsLine", { s: K.fmtInt(obs.s), g: groupLabel(obs.gid) }) : "";
      obsHint.hidden = !obsHint.textContent;
    };
    hints();
    const sp = c.speed;
    // прогноз теста скорости группы «≈ N ГБ/мес»: формула forecast сервера, но по выходам группы без «не проверять
    // скорость»; бюджет в месяц (общий на сервер) — потолок, как у forecast: больше него тесты не потратят (REV-s1-t8m П-1).
    // 3.3.7.16: тест мерит и отдачу — плановый отдаёт до 1/4 приёма (решение координатора 03.11; ручной и «Измерить
    // скорость всех» — полностью, в плановый прогноз они не входят); своя ссылка группы — без отдачи (как forecast)
    const spMonth = el("span", { class: "gx-hint" });
    const spHint = () => {
      const pr = (pol() && pol().policy.probes && pol().policy.probes.speed) || {};
      const n = ids.filter((id) => { const r = rowOf(id); return !(r && r.speedSkip); }).length;
      const gb = n * (30 * 24 / (sp.every_h || 6)) * (Number(pr.max_mb) || 10) * (1 + (upOn(sp) ? PLAN_UP : 0)) / 1000, cap = Number(pr.budget_month_gb);
      spMonth.textContent = !n ? "" : cap > 0 && gb > cap ? t("ep.speedMonthCap", { cap: K.fmtNum1(cap), n: K.fmtNum1(gb) }) : t("ep.speedMonth", { n: K.fmtNum1(gb) });
    };
    spHint();
    const speedOpts = el("div", { class: "kk-eg-speed", hidden: !sp.enabled },
      el("label", { class: "kk-eg-w" }, el("span", { text: t("ep.speedEvery") }), U.select(SPEED_H.map((h) => ({ v: String(h), l: t("ep.hours", { n: h }) })), String(sp.every_h), (v) => { sp.every_h = Number(v); spHint(); changed(gid); }, { aria: t("ep.speedEvery") })),
      spMonth, el("span", { class: "gx-hint", text: t("ep.speedCommon") }));
    const speedSw = swLive(t("ep.speed"), t("ep.speedD"), () => sp.enabled, (v) => { sp.enabled = v; speedOpts.hidden = !v; touchPreset(g); changed(gid); });
    speedSw.setAttribute("data-eg-speed", gid);           // сюда ведёт «Тест скорости» из «Уровней» (toSpeed)
    // страна: вкл./выкл. и частота (geo.every_h, 1–168 ч — policy._validate)
    const geoH = [6, 12, 24, 48];
    if (c.geo.every_h && geoH.indexOf(c.geo.every_h) < 0) geoH.push(c.geo.every_h);
    const geoOpts = el("label", { class: "kk-eg-w", hidden: !c.geo.enabled }, el("span", { text: t("ep.geoEvery") }),
      U.select(geoH.sort((a, b) => a - b).map((h) => ({ v: String(h), l: t("ep.hours", { n: h }) })), String(c.geo.every_h || 24), (v) => { c.geo.every_h = Number(v); touchPreset(g); changed(gid); }, { aria: t("ep.geoEvery") }));
    const geo = swLive(t("ep.geo"), t("ep.geoD"), () => !!c.geo.enabled, (v) => { c.geo.enabled = v; geoOpts.hidden = !v; touchPreset(g); changed(gid); }, { last: true });
    // q38: профиль экономии проб (Экономно / Умно / Быстро -> checks.pace)
    const curPace = () => (PACE.indexOf(c.pace) >= 0 ? c.pace : "smart");
    const paceHost = el("div", { "data-eg-pace": gid });
    const drawPace = () => {
      const cp = curPace();
      paceHost.replaceChildren(U.seg(PACE.map((v) => ({ label: t("ep.pace." + v), on: cp === v,
        pick: () => { c.pace = v; drawPace(); changed(gid); } })), { label: t("ep.paceLabel"), hint: t("ep.paceD." + cp), aria: t("ep.paceLabel") }));
    };
    drawPace();
    return el("div", { class: "kk-eg-blk" }, sub(t("ep.checks"), ""), el("span", { class: "kk-eg-l", text: t("ep.freq") }), freq,
      everyBox, freqHint, obsHint, restart, paceHost, speedSw, speedOpts, geo, geoOpts);
  }
  // ── условия (SE §7.2): пересказ, вкл/выкл, удалить, «+ условие» из шаблонов и форма условия целиком ─────────────
  // метрика -> единицы и операторы (как policy.METRICS); service — только если у группы есть сервисы в проверках
  const METRIC_UI = {
    rtt: { units: ["ms", "x_norm"], ops: [">", "<"] }, loss: { units: ["pct"], ops: [">", "<"] }, jitter: { units: ["ms"], ops: [">", "<"] },
    speed: { units: ["mbps"], ops: ["<", ">"] }, traffic: { units: ["gb_day", "gb_month"], ops: [">", "<"] },
    country: { units: ["iso"], ops: ["!=", "=="] }, country_changed: { units: ["bool"], ops: ["=="] }, service: { units: ["ok"], ops: ["=="] },
  };
  const NUM_METRIC = (m) => ["rtt", "loss", "jitter", "speed", "traffic"].indexOf(m) >= 0;
  const holdText = (h) => (h && h.samples ? t("ep.holdN", { n: h.samples }) : t("ep.holdMin", { n: (h && h.minutes) || 1 }));
  function condText(c) {
    if (c.metric === "country_changed") return t("ep.cond.country_changed");
    if (c.metric === "service") return t(c.value ? "ep.cond.serviceOk" : "ep.cond.serviceBad", { s: c.service || "" });
    return tk("ep.cond.", c.metric, { op: c.op, v: c.value, u: c.unit === "iso" ? "" : tk("ep.unit.", c.unit) }).trim();
  }
  function ruleText(r) {
    const cs = (r.when && r.when.conds) || [];
    const what = cs.map(condText).join(r.when.match === "any" ? t("ep.or") : t("ep.and"));
    return t("ep.ruleText2", { what, hold: holdText(r.when.hold), then: tk("ep.then.", r.then) });
  }
  // период замера группы, с: «Лениво» — 15 (§3.2), «Своя» — every_s; для пересказа «≈ 30 с до ухода»
  // Для TCP — 60 с. Для прочих проверок, как в policy.p_nom ядра (С3), наибольший номинальный период среди видов выходов правила —
  // xray: период единой обсерватории узла (самая частая зарубежная группа с выходами, «Лениво» — 120 с); AWG: проба
  // отклика под трафиком max(3P, 30); российская группа и «Лениво» — 15 с; виды неизвестны — оба вида.
  const FREQ_P = { lazy: 15, often: 10, normal: 30, rare: 120 };   // policy.FREQ_P
  const LAZY_WAKE_MIN = 5;                                          // collect.LAZY_WAKE_S / 60
  function freqP(g) {
    const fr = (g && g.checks && g.checks.freq) || {};
    if (fr.mode === "custom") return typeof fr.every_s === "number" && fr.every_s > 0 ? Math.trunc(fr.every_s) : FREQ_P.often;
    if (g && g.role === "ru" && !(fr.mode in FREQ_P)) return 15;
    return FREQ_P[fr.mode] || FREQ_P.often;
  }
  const isLazy = (g) => !!(g && g.checks && g.checks.freq && g.checks.freq.mode === "lazy");
  const exitsOfG = (g) => [].concat(...((g && g.tiers) || []).map((tr) => tr.exits || []));
  const kindOf = (id) => { const r = rowOf(id); return !r ? null : r.kind === "xray" || r.kind === "vless" ? "xray" : r.kind === "awg" ? "awg" : null; };
  // общая проверка xray узла (policy.observatory_s): {s, gid} самой частой зарубежной группы с выходами; у группы g —
  // её черновик. observatoryS — только период (для pNom), observatoryOf — ещё и чья (строка «её задаёт группа «G»»)
  function observatoryOf(g) {
    const p = pol(), groups = p ? p.policy.groups.map((x) => (x.id === g.id ? g : x)) : [g];
    // как ядро с pool: выход без строки в списке выходов (удалён, ещё не в пуле) не считается; список не прочитан —
    // считаются все (ядро без pool)
    const known = exitsKnown();
    let best = null;
    groups.forEach((x) => {
      if ((x.role || "abroad") !== "abroad") return;
      const ids = exitsOfG(x).filter((id) => { const r = rowOf(id); return known ? !!r && (r.role || "abroad") === "abroad" : true; });
      if (!ids.length) return;
      const v = isLazy(x) ? 120 : freqP(x);
      if (best === null || v < best.s) best = { s: v, gid: x.id };
    });
    return best;
  }
  // строка «xray-выходы проверяются общей проверкой … её задаёт группа «G»»: только у зарубежной группы (ядро:
  // policy.period — у российской xray-выходы проверяются её частотой; REV-s1-t8m З-4), когда общую задаёт другая
  // группа и она чаще своей частоты группы
  function obsLineOf(g) {
    if (!g || (g.role || "abroad") !== "abroad") return null;
    const obs = observatoryOf(g), mine = isLazy(g) ? 120 : freqP(g);
    return obs && obs.gid !== g.id && mine > obs.s ? obs : null;
  }
  function observatoryS(g) { const o = observatoryOf(g); return o ? o.s : null; }
  function pNom(g, r, side) {
    if (r && (side ? [r[side]] : [r.when, r.back]).some((s) => s && Array.isArray(s.conds) && s.conds.some((c) => c && c.metric === "rtt"))) return 60;
    if ((g && g.role === "ru") || isLazy(g)) return 15;
    const sel = r && r.exits !== undefined ? r.exits : "all";
    const ids = Array.isArray(sel) ? sel : exitsOfG(g);
    const want = new Set(ids.map(kindOf).filter(Boolean));
    if (sel && typeof sel === "object" && !Array.isArray(sel) && sel.kind) { want.clear(); want.add(sel.kind); }
    if (!want.size) { want.add("awg"); want.add("xray"); }
    const out = [];
    if (want.has("xray")) out.push(observatoryS(g) || freqP(g));
    if (want.has("awg")) out.push(Math.max(3 * freqP(g), 30));
    return Math.max(...out);
  }
  const holdS = (h, p) => (!h ? null : typeof h.minutes === "number" ? h.minutes * 60 : typeof h.samples === "number" ? h.samples * p : null);
  const durText = (sec) => (sec < 120 ? t("ep.aboutS", { n: Math.round(sec) }) : t("ep.aboutMin", { n: Math.round(sec / 60) }));
  function ruleTimes(r, g) {
    const ls = holdS(r.when.hold, pNom(g, r, "when")), bs = r.back && !r.back.manual ? holdS(r.back.hold, pNom(g, r, "back")) : null;
    const leave = ls !== null ? t("ep.leaveIn", { d: durText(ls) }) : "";
    const back = r.back && r.back.manual ? t("ep.backManual") : bs !== null ? t("ep.backIn", { d: durText(bs) }) : "";
    const hasTcp = [r.when, r.back].some((s) => s && s.conds?.some((c) => c.metric === "rtt"));
    const ids = Array.isArray(r.exits) ? r.exits : exitsOfG(g);
    const udp = hasTcp && ids.some((id) => {
      if (r.exits?.kind && kindOf(id) !== r.exits.kind) return false;
      return rowOf(id)?.udpTransport;
    });
    return [[leave, back].filter(Boolean).join(", "), udp ? t("ep.tcpOnly") : ""].filter(Boolean).join(" · ");
  }
  // Ошибки формы условия — те же правила и в том же порядке, что у ядра (policy._validate_rule, _side_ok): {место:
  // текст}; есть ошибка — «Сохранить» неактивна. Место: when | when.<i> | when.hold | back | back.<i> | back.hold | exits.
  // Сверх ядра одно: пустой выбор выходов («для выходов: выбрать…» без галочек). Сверка с ядром — tests/test_panel_live_s1.
  function ruleErrors(r, g) {
    const e = {};
    const put = (k, v) => { if (!e[k]) e[k] = v; };
    const svc = ((g.checks && g.checks.services) || []).map((s) => s && s.id);
    const side = (sd, key) => {                          // -> false: дальше ядро не смотрит (неверная выдержка)
      const cs = (sd && sd.conds) || [];
      if (!Array.isArray(sd && sd.conds) || !cs.length || cs.length > 5) put(key, t("ep.err.conds"));
      cs.forEach((c, i) => {
        const k = key + "." + i, ui = METRIC_UI[c.metric], v = c.value;
        if (!ui) { put(k, t("ep.err.value")); return; }
        if (ui.ops.indexOf(c.op) < 0 && !(c.metric === "service" && c.op === "!=")) put(k, t("ep.err.value"));
        if (ui.units.indexOf(c.unit === undefined ? ui.units[0] : c.unit) < 0) put(k, t("ep.err.value"));
        if (c.metric === "service" || c.metric === "country_changed") { if (typeof v !== "boolean") put(k, t("ep.err.value")); }
        else if (c.metric === "country") { if (!(typeof v === "string" && /^[A-Z]{2}$/.test(v))) put(k, t("ep.err.iso")); }
        else if (!(typeof v === "number" && isFinite(v) && v >= 0 && (c.metric !== "loss" || v <= 100))) put(k, t("ep.err.value"));
        if (c.metric === "service" && svc.indexOf(c.service) < 0) put(k, t("ep.err.service"));
        if (c.metric === "loss" && c.min_fails !== undefined && !(Number.isInteger(c.min_fails) && c.min_fails >= 1 && c.min_fails <= 10)) put(k, t("ep.err.value"));
      });
      const h = sd && sd.hold;
      if (h !== undefined && h !== null) {
        const keys = ["samples", "minutes"].filter((x) => x in h);
        const ok = keys.length === 1 && ((Number.isInteger(h.samples) && h.samples >= 1 && h.samples <= 100) || (typeof h.minutes === "number" && isFinite(h.minutes) && h.minutes > 0 && h.minutes <= 1440));
        if (!ok) { put(key + ".hold", t("ep.err.hold")); return false; }
      }
      return true;
    };
    const sel = r.exits === undefined ? "all" : r.exits;
    if (Array.isArray(sel)) { const own = exitsOfG(g); if (!sel.length || sel.some((id) => own.indexOf(id) < 0)) put("exits", t("ep.err.exits")); }
    if (!side(r.when, "when")) return e;
    const back = r.back;
    if (back === null || back === undefined) {
      if (["degraded", "standby", "remove"].indexOf(r.then) >= 0) put("back", t("ep.err.back"));
      return e;
    }
    const manual = back.manual === true;
    if ((!manual || (back.conds || []).length) && !side(back, "back")) return e;
    if (r.then === "remove" && !manual && !back.hold) put("back.hold", t("ep.err.removeBack"));
    ((r.when && r.when.conds) || []).forEach((c) => {
      if (c.op !== ">" && c.op !== "<") return;
      (back.conds || []).forEach((b) => {
        if (b.metric !== c.metric || (b.unit === undefined ? c.unit : b.unit) !== c.unit || typeof b.value !== "number" || typeof c.value !== "number") return;
        const good = c.op === ">" ? b.op === "<" && b.value < c.value : b.op === ">" && b.value > c.value;
        if (!good) put("back", t("ep.err.backSide"));
      });
    });
    const ls = holdS(r.when.hold, pNom(g, r, "when")), bs = holdS(back.hold, pNom(g, r, "back"));
    if (ls !== null && bs !== null && bs < ls) put("back.hold", t("ep.err.backHold"));
    return e;
  }
  const BACK_KEPT = new WeakMap();                        // условие -> отложенные conds/hold возврата («Только вручную»)
  function setManual(r, on) {
    if (on) {
      if ((r.back.conds || []).length || r.back.hold) BACK_KEPT.set(r, { conds: r.back.conds || [], hold: r.back.hold });
      r.back = { match: r.back.match || "all", conds: [], manual: true };
      return;
    }
    const kept = BACK_KEPT.get(r);
    r.back = Object.assign({ match: r.back.match || "all" }, kept ? copy(kept) : { conds: [], hold: { minutes: 5 } }, { manual: false });
    if (!kept) {                                          // по первой проверке ухода, с хорошей стороны — как при «ухудшен»
      const c0 = r.when.conds[0];
      if (c0) { const bc = copy(c0); if (bc.op === ">" || bc.op === "<") { bc.op = c0.op === ">" ? "<" : ">"; if (typeof c0.value === "number") bc.value = Math.round(c0.value * (c0.op === ">" ? 0.7 : 1.5) * 10) / 10; } else if (typeof bc.value === "boolean") bc.value = !bc.value; r.back.conds = [bc]; }
    }
  }
  // ошибки условий на всю группу (policy.validate: проверок ухода во всех условиях группы — не больше 5)
  const whenConds = (g) => (g.rules || []).reduce((n, r) => n + ((r && r.when && Array.isArray(r.when.conds)) ? r.when.conds.length : 0), 0);
  function groupRuleErrors(g) { const n = whenConds(g); return n > 5 ? { rules: t("ep.err.condsGroup", { n }) } : {}; }
  const RULE_OPEN = Object.create(null);                 // gid -> id условия, у которого открыта форма
  function rulesBlock(gid) {
    const g = forms[gid].draft;
    const list = el("ul", { class: "kk-eg-rules" });
    if (!g.rules.length) list.append(el("li", { class: "kk-eg-empty", text: t("ep.noRules") }));
    g.rules.forEach((r, i) => {
      const bad = Object.keys(ruleErrors(r, g)).length > 0;
      // строка 40 (HANDOFF r3): переключатель · пересказ · «≈ … до ухода, … до возврата» · «Изменить» · ×; подпись —
      // <label> переключателя (нажатие по тексту переключает, как строка gx-sw раньше)
      const sid = "eg-rs-" + gid + "-" + i;
      const sw = el("button", { type: "button", class: "kk-eg-rule__sw", id: sid, role: "switch", "aria-checked": String(!!r.enabled), "aria-labelledby": sid + "-l" }, el("span", { class: "gx-track" }));
      sw.addEventListener("click", () => { r.enabled = !r.enabled; sw.setAttribute("aria-checked", String(r.enabled)); touchPreset(g); changed(gid); });
      const times = ruleTimes(r, g);
      const isOpen = RULE_OPEN[gid] === r.id;
      // открытое условие (владелец 29.10, экран Г): сроки «≈ … до ухода, ≈ … до возврата» — один раз, под формой;
      // фраза в строке — живая (правки формы карточку не пересобирают)
      const head = el("span", { text: ruleText(r) });
      const text = el("label", { class: "kk-eg-rule__t", id: sid + "-l", for: sid }, head, times && !isOpen ? el("span", { class: "kk-eg-rule__d", text: " · " + times }) : null);
      const edit = U.btn(t(isOpen ? "ep.ruleClose" : "ep.ruleEdit"), "ghost", () => { RULE_OPEN[gid] = isOpen ? null : r.id; renderCard(gid); }, { icon: isOpen ? "chevron-up" : "pencil" });
      edit.setAttribute("aria-expanded", String(isOpen));
      const del = U.btn("", "ghost", () => { g.rules.splice(i, 1); if (RULE_OPEN[gid] === r.id) RULE_OPEN[gid] = null; touchPreset(g); edited(gid); }, { icon: "xmark", tip: t("ep.ruleDel"), aria: t("ep.ruleDel") });
      list.append(el("li", { class: "kk-eg-rule" + (bad ? " is-bad" : ""), "data-hold-row": "egr:" + gid + ":" + i }, sw, text, el("span", { class: "kk-eg-rule__btns" }, edit, del)));
      if (isOpen) list.append(el("li", { class: "kk-eg-rulef" }, ruleForm(gid, r, (s) => { head.textContent = s; })));
    });
    const tpl = Object.keys(RULE_TPL).filter((k) => k !== "service" || ((g.checks && g.checks.services) || []).length).map((k) => ({ label: t("ep.tpl." + k), on: () => {
      if (g.rules.length >= 20) return;
      const r = RULE_TPL[k](g); g.rules.push(r); RULE_OPEN[gid] = r.id; touchPreset(g); edited(gid);
    } }));
    const add = U.btn(t("ep.addRule"), "tertiary", (ev, b) => K.openMenu(b, tpl, { label: t("ep.addRule") }), { icon: "plus" });
    add.setAttribute("aria-haspopup", "menu");
    const full = whenConds(g) >= 5;                        // у шаблона одна проверка ухода — шестая не пройдёт ядро
    if (full) { add.disabled = true; add.title = t("ep.err.condsFull"); }
    const gErr = groupRuleErrors(g).rules;
    return el("div", { class: "kk-eg-blk" }, sub(t("ep.rules"), t("ep.rulesText")), list, gErr ? el("span", { class: "gx-hint gx-hint--bad kk-eg-err", role: "alert", text: gErr }) : null,
      el("div", { class: "kk-eg-acts" }, add, full ? el("span", { class: "gx-hint", text: t("ep.err.condsFull") }) : null));
  }
  // Форма условия (SE §7.2): «Если [все из ▼] … держится … → … Вернуть, когда … Для выходов … Сообщить в бот».
  // Правки — в черновике группы (полоса «Сохранить» группы); значения — без пересборки карточки (фокус остаётся в поле),
  // строки условий (+/×) и смена метрики — с пересборкой. Вид — экран Г «Условие фразой» (PROMPT-stage1-ui §Г, владелец
  // 29.10): колонка подписей и колонка полей, проверка — поля в строку и «×» справа, «Только вручную» — в строке
  // «Вернуть, когда», «Сообщить в бот» — в строке «Для выходов»; под фразой — только сроки. onText(фраза) — в строку.
  function ruleForm(gid, r, onText) {
    const g = forms[gid].draft;
    const errBox = {};                                    // место -> элемент текста ошибки
    const isoBack = [];                                   // поля кода страны в возврате (зеркало кода из ухода)
    const errEl = (key) => (errBox[key] = el("span", { class: "gx-hint gx-hint--bad kk-eg-err", role: "alert" }));
    const summary = el("div", { class: "gx-hint kk-eg-rsum" });
    const says = () => { const s = ruleTimes(r, g); summary.textContent = s; summary.hidden = !s; if (onText) onText(ruleText(r)); };
    const refresh = () => {
      const e = ruleErrors(r, g);
      Object.keys(errBox).forEach((k) => { errBox[k].textContent = e[k] || ""; errBox[k].hidden = !e[k]; });
      says();
      touchPreset(g); changed(gid);
    };
    const rebuild = () => { touchPreset(g); edited(gid); };
    const services = (g.checks && g.checks.services) || [];
    const metrics = Object.keys(METRIC_UI).filter((m) => m !== "service" || services.length);
    // строка фразы: подпись (колонка подписей) и поля; переключатель в конце строки — справа
    const rrow = (label, ...f) => el("div", { class: "kk-eg-rrow" }, el("span", { class: "kk-eg-l", text: label }), el("div", { class: "kk-eg-rrow__f" }, ...f.filter(Boolean)));
    // переключатель в строке (экран Г: «[ ] только вручную», «[✓] Сообщить в бот»); пояснение — подсказкой
    const swIn = (title, desc, get, set) => {
      const b = el("button", { type: "button", class: "kk-eg-rsw", role: "switch", "aria-checked": String(!!get()), title: desc }, el("span", { class: "gx-track" }), el("span", { text: title }));
      b.addEventListener("click", () => { const v = !get(); set(v); b.setAttribute("aria-checked", String(v)); });
      return b;
    };
    const matchSel = (sd) => U.select([{ v: "all", l: t("ep.matchAll") }, { v: "any", l: t("ep.matchAny") }], sd.match || "all", (v) => { sd.match = v; refresh(); }, { aria: t("ep.match") });
    function condRow(sd, key, c, i) {
      const ui = METRIC_UI[c.metric] || METRIC_UI.rtt;
      const metric = U.select(metrics.map((m) => ({ v: m, l: tk("ep.metric.", m) })), c.metric, (v) => {
        const u = METRIC_UI[v];
        Object.keys(c).forEach((k) => delete c[k]);
        Object.assign(c, { metric: v, op: u.ops[0], unit: u.units[0], value: v === "country" ? "" : v === "country_changed" ? true : v === "service" ? false : 0 });
        if (v === "service") c.service = services[0] ? services[0].id : "";
        rebuild();
      }, { aria: t("ep.metricL") });
      const parts = [metric];
      if (c.metric === "service") {
        parts.push(U.select(services.map((x) => ({ v: x.id, l: x.name || x.id })), c.service, (v) => { c.service = v; refresh(); }, { aria: t("ep.serviceL") }),
          U.select([{ v: "false", l: t("ep.svcBad") }, { v: "true", l: t("ep.svcOk") }], String(!!c.value), (v) => { c.value = v === "true"; refresh(); }, { aria: t("ep.svcL") }));
      } else if (c.metric !== "country_changed") {
        if (ui.ops.length > 1) parts.push(U.select(ui.ops.map((o) => ({ v: o, l: tk("ep.op.", o === ">" ? "gt" : o === "<" ? "lt" : o === "==" ? "eq" : "ne") })), c.op, (v) => { c.op = v; refresh(); }, { aria: t("ep.opL") }));
        if (c.metric === "country") {
          const inp = U.input({ value: c.value || "", aria: t("ep.isoL"), ph: "DE", max: 2 });
          inp.classList.add("kk-eg-iso");
          if (key === "back") isoBack.push({ c, inp });
          inp.addEventListener("input", () => {
            const was = c.value;
            c.value = inp.value.trim().toUpperCase();
            // «Страна не та»: код вводится один раз — возврат с тем же (пустым или прежним) кодом берёт новый
            if (key === "when") isoBack.forEach((b) => { if (b.c.metric === "country" && (!b.c.value || b.c.value === was)) { b.c.value = c.value; b.inp.value = c.value; } });
            refresh();
          });
          parts.push(inp);
        } else {
          const inp = U.input({ value: c.value, aria: t("ep.valueL"), type: "number", num: true, im: "decimal" });
          inp.classList.add("kk-eg-num");
          inp.addEventListener("input", () => { const v = Number(inp.value); c.value = inp.value === "" || !isFinite(v) ? null : v; refresh(); });
          parts.push(inp);
          if (ui.units.length > 1) parts.push(U.select(ui.units.map((u) => ({ v: u, l: tk("ep.unit.", u) })), c.unit, (v) => { c.unit = v; refresh(); }, { aria: t("ep.unitL") }));
          else parts.push(el("span", { class: "gx-desc", text: tk("ep.unit.", c.unit) }));
        }
      }
      // «×» у каждой проверки (экран Г); у единственной — неактивен: ядро требует от 1 до 5 проверок
      const one = sd.conds.length < 2;
      const del = U.btn("", "ghost", one ? null : () => { sd.conds.splice(i, 1); rebuild(); }, { icon: "xmark", tip: t(one ? "ep.err.conds" : "ep.condDel"), aria: t("ep.condDel"), dis: one });
      // перенос — между парами «метрика и оператор» / «значение и единица» (на узкой форме — две строки)
      const pair = (xs) => (xs.length ? el("span", { class: "kk-eg-cond__p" }, ...xs) : null);
      return el("div", { class: "kk-eg-cond" }, el("div", { class: "kk-eg-cond__f" }, pair(parts.slice(0, 2)), pair(parts.slice(2))), del, errEl(key + "." + i));
    }
    function condsBlock(sd, key) {
      const rowsN = sd.conds.map((c, i) => condRow(sd, key, c, i));
      const addC = sd.conds.length < 5 && (key !== "when" || whenConds(g) < 5) ? U.btn(t("ep.addCond"), "tertiary", () => { const m = sd.conds[0] ? sd.conds[0].metric : "rtt"; const u = METRIC_UI[m]; sd.conds.push({ metric: m, op: u.ops[0], value: 0, unit: u.units[0] }); rebuild(); }, { icon: "plus", cls: "kk-eg-add" }) : null;
      return [...rowsN, addC, errEl(key)];
    }
    function holdRow(sd, key) {
      const kind = sd.hold && sd.hold.samples ? "samples" : "minutes";
      const n = kind === "samples" ? sd.hold.samples : (sd.hold && sd.hold.minutes) || 1;
      const inp = U.input({ value: n, aria: t("ep.holdL"), type: "number", num: true, im: "numeric" });
      inp.classList.add("kk-eg-num");
      inp.addEventListener("input", () => { const v = Number(inp.value); sd.hold = kind === "samples" ? { samples: inp.value === "" ? 0 : v } : { minutes: inp.value === "" ? 0 : v }; refresh(); });
      const how = U.select([{ v: "samples", l: t("ep.holdSamples") }, { v: "minutes", l: t("ep.holdMinutes") }], kind, (v) => { sd.hold = v === "samples" ? { samples: Math.max(1, Math.round(n)) } : { minutes: n }; rebuild(); }, { aria: t("ep.holdHow") });
      return rrow(t("ep.holds"), inp, how, errEl(key + ".hold"));
    }
    const thenSel = U.select(["degraded", "standby", "remove", "push"].map((v) => ({ v, l: tk("ep.then.", v) })), r.then, (v) => {
      r.then = v;
      if (v === "push") r.back = null;
      else if (!r.back) {
        // возврат по первой проверке ухода — с хорошей стороны порога (для «>» — 70 % от него), держится дольше ухода
        const c0 = Object.assign({ metric: "rtt", op: ">", value: 300, unit: "ms" }, r.when.conds[0] || {});
        const bc = Object.assign({}, c0);
        if (c0.op === ">" || c0.op === "<") { bc.op = c0.op === ">" ? "<" : ">"; if (typeof c0.value === "number") bc.value = Math.round(c0.value * (c0.op === ">" ? 0.7 : 1.5) * 10) / 10; }
        else if (typeof c0.value === "boolean") bc.value = !c0.value;      // сервис, «страна сменилась»: оператор один — «==»
        else if (c0.op === "!=" || c0.op === "==") bc.op = c0.op === "!=" ? "==" : "!=";
        r.back = { match: "all", conds: [bc], hold: { minutes: Math.max(5, (r.when.hold && r.when.hold.minutes) || 0) }, manual: false };
      }
      rebuild();
    }, { aria: t("ep.thenL") });
    const kids = [
      rrow(t("ep.if"), matchSel(r.when)),
      ...condsBlock(r.when, "when"), holdRow(r.when, "when"),
      rrow(t("ep.then"), thenSel),
    ];
    if (r.then !== "push" && r.back) {
      const manual = !!r.back.manual;
      // «Только вручную» не шлёт условия возврата (ядро проверило бы и их, policy._validate_rule): они откладываются и
      // возвращаются, если снять галочку
      kids.push(rrow(t("ep.backWhen"), manual ? null : matchSel(r.back), swIn(t("ep.backManualL"), t("ep.backManualD"), () => !!r.back.manual, (v) => { setManual(r, v); rebuild(); })));
      if (!manual) kids.push(...condsBlock(r.back, "back"), holdRow(r.back, "back"));
      else kids.push(errEl("back"), errEl("back.hold"));
    }
    // «Для выходов»: все выходы этой группы | AWG | xray | выбрать… (SE §7.2)
    const exMode = Array.isArray(r.exits) ? "pick" : r.exits && r.exits.kind ? r.exits.kind : "all";
    const exSel = U.select([{ v: "all", l: t("ep.exAll") }, { v: "awg", l: "AmneziaWG" }, { v: "xray", l: "xray" }, { v: "pick", l: t("ep.exPick") }], exMode, (v) => {
      r.exits = v === "all" ? "all" : v === "pick" ? [].concat(...g.tiers.map((x) => x.exits)) : { kind: v };
      rebuild();
    }, { aria: t("ep.exL") });
    kids.push(rrow(t("ep.exL"), exSel, swIn(t("ep.pushL"), t("ep.pushD"), () => r.push !== false, (v) => { r.push = v; refresh(); })));
    if (Array.isArray(r.exits)) {
      const box = el("div", { class: "kk-eg-expick" });
      [].concat(...g.tiers.map((x) => x.exits)).forEach((id) => {
        const cb = el("input", { type: "checkbox", "aria-label": exitName(id) });
        cb.checked = r.exits.indexOf(id) >= 0;
        cb.addEventListener("change", () => { r.exits = cb.checked ? r.exits.concat([id]) : r.exits.filter((x) => x !== id); refresh(); });
        box.append(el("label", { class: "kk-eg-expick__i" }, cb, el("span", { text: exitName(id) })));
      });
      kids.push(box, errEl("exits"));
    }
    kids.push(summary);
    const n = el("div", { class: "kk-eg-rform", role: "group", "aria-label": t("ep.ruleForm") }, ...kids.filter(Boolean));
    // ошибки и пересказ — сразу (без пересборки)
    setTimeout(() => { const e = ruleErrors(r, g); Object.keys(errBox).forEach((k) => { errBox[k].textContent = e[k] || ""; errBox[k].hidden = !e[k]; }); says(); }, 0);
    return n;
  }
  // «Удалить группу» несохранёнными правками не блокируется (круг 1 №29б): окно удаления говорит, что они отменятся
  // кнопки «сразу» над группами: выключены, пока у группы несохранённые правки (обновить без пересборки карточек)
  function refreshButtons() {
    document.querySelectorAll("[data-eg-add]").forEach((b) => { const w = unsavedWhy(b.dataset.egAdd); b.disabled = !!w; b.title = w; });
    document.querySelectorAll("[data-eg-std]").forEach((b) => { const w = unsavedWhy(b.dataset.egStd); b.disabled = !!w; b.title = w; });
    document.querySelectorAll("[data-eg-move]").forEach((b) => { const r = rowOf(b.dataset.egMove); const w = (r && unsavedWhy(r.group)) || exUnsaved(b.dataset.egMove); b.disabled = !!w; b.title = w; });
    document.querySelectorAll("[data-eg-more]").forEach((b) => { const f = forms[b.dataset.egMore]; if (f) { if (freqValid(f.draft)) b.removeAttribute("aria-disabled"); else b.setAttribute("aria-disabled", "true"); } });
    syncAccent();
    actionsLive.forEach((ca) => ca.refresh());
  }
  // Одна акцентная кнопка на экран (UX-аудит 20.10, «Акценты»): правки в раскрытой форме — акцент у «Сохранить» её
  // полосы; иначе плашка «Появились группы» — у «Включить «Стандарт»»; иначе — у «+ Группа». Остальные — обычные
  const hintShown = () => { const p = pol(), m = p ? p.policy.groups.find((g) => g.id === "main") : null; return !!(p && !p.policy.hint_seen && m && m.preset === "compat"); };
  const editShown = () => Object.keys(forms).some((gid) => open[gid] === true && dirtyOf(gid)) || (speedForm.open && speedDirty());
  const accentOf = (which) => (editShown() ? "save" : hintShown() ? "hint" : "add") === which;
  function syncAccent() {
    document.querySelectorAll("[data-eg-acc]").forEach((b) => { const on = accentOf(b.dataset.egAcc); b.classList.toggle("ga-btn--primary", on); b.classList.toggle("ga-btn--tertiary", !on); });
  }
  const actionsLive = new Set();
  const track = (ca) => { actionsLive.add(ca); return ca; };

  // ── окна: новая группа, удаление группы, «Добавить выход…», «Перенести в группу…» ─────────────────────────────
  // «+ Группа» (SPEC-groups §8.1; кадр 1.7): имя → роль радио без номеров «Зарубежная / Российская» (роль задаётся при
  // создании и потом не меняется) → у российской сервер сразу ставит набор «Дом» и последний шаг «с сервера напрямую».
  // role0 — роль по умолчанию (из части «Российские группы» — российская)
  function addGroupDialog(role0) {
    const st = { role: role0 === "ru" ? "ru" : "abroad" };
    const inp = U.input({ max: 64, aria: t("ep.groupName"), ph: t(st.role === "ru" ? "ep.groupNamePhRu" : "ep.groupNamePh") });
    const err = el("div", { class: "kk-dlg-err", role: "alert" });
    const ruNote = el("div", { class: "kk-rsnote", hidden: st.role !== "ru" }, K.icon("circle-info", 14), el("span", { text: t("ep.roleRuNote") }));
    const role = radioLive([{ v: "abroad", title: t("ep.roleAbroad"), desc: t("ep.roleAbroadD") },
      { v: "ru", title: t("ep.roleRu"), desc: t("ep.roleRuD"), chips: [K.domMark(12, "gx-chip gx-chip--tag")] }], () => st.role,
    (v) => { st.role = v; ruNote.hidden = v !== "ru"; inp.placeholder = t(v === "ru" ? "ep.groupNamePhRu" : "ep.groupNamePh"); }, { aria: t("ep.role") });
    const d = K.openDialog({ icon: "pool", size: "560px", title: t("ep.newGroup"), sub: t("ep.newGroupSub"),
      blocks: [U.field(t("ep.groupName"), inp), el("span", { class: "kk-eg-l", text: t("ep.role") }), role, el("span", { class: "gx-hint", text: t("ep.roleOnce") }), ruNote, err] });
    const go = async (dup) => {
      const name = inp.value.trim();
      if (!name) { inp.setAttribute("aria-invalid", "true"); err.textContent = t("kit.nameEmpty"); inp.focus(); return; }
      try {
        await K.API.groups.add({ name, role: st.role, allow_duplicate: dup || undefined, rev: readRev() });
        d.close(); Promise.resolve(reread()).then(() => K.toast(t("ep.groupAdded", { g: name }), "", "success"));
      } catch (e) {
        const k = Kit.errKind(e);
        if (k === "dup") { err.replaceChildren(el("span", { text: t("kit.dupQ", { name }) }), U.btn(t("kit.dupYes"), "tertiary", () => go(true))); return; }
        if (k === "changed") { await reread(); err.textContent = t("kit.recount"); return; }
        err.textContent = k === "busy" ? t("kit.busy") : (e && e.message) || t("kit.failed");
      }
    };
    inp.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); go(false); } });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), U.btn(t("ep.createGroup"), "primary", () => go(false), { md: true })]);
    setTimeout(() => inp.focus(), 30);
  }
  // «Удалить группу» (SE §7.1, D-077; SPEC-groups §8.5): что спросить, говорит сервер — прогон без параметров отвечает
  // 409 «need» (выходы; люди, устройства и маршрут узла с этой группой; прокси бота, новые ключи, подписки). Окно
  // показывает только нужные выборы и шлёт только их; появилось новое (кто-то сослался на группу, пока окно открыто) —
  // выбор дорисовывается и прогон повторяется. Людям «напрямую» не предлагается: это трафик мимо выходов.
  const isNeed = (e) => !!e && e.status === 409 && e.code === "need";
  const isRuLast = (e) => !!e && e.status === 409 && e.code === "ru_last" && !!e.data && Array.isArray(e.data.exits) && e.data.exits.length > 0;
  function mergeNeed(a, b) {
    const out = Object.assign({}, a || {}, b || {});
    out.uses = [].concat((a && a.uses) || [], (b && b.uses) || []).filter((u, i, all) => all.indexOf(u) === i);
    return out;
  }
  // параметры DELETE по ответу «need»: только нужные (subs_to лишний раз не берёт замок подписок)
  function delParams(need, st) {
    const n = need || {}, uses = n.uses || [], o = {};
    if (st.drop) o.exits = "drop";                    // решение 8а: последняя российская — вместе с ключами
    else if (n.exits) o.exits_to = st.to;
    if (n.refs) o.reassign = st.reassign;
    if (uses.indexOf("tg_proxy") >= 0) o.tg_proxy_to = st.to;
    if (uses.indexOf("new_exits") >= 0) o.new_exits_to = st.to;
    if (uses.indexOf("subs") >= 0) o.subs_to = st.to;
    return o;
  }
  function delGroupDialog(gid) {
    const p = pol(), g = groupOf(gid);
    if (!p || !g) return;
    const ru = (g.role || "abroad") === "ru";
    const same = p.policy.groups.filter((x) => x.id !== gid && (x.role || "abroad") === (g.role || "abroad"));
    const abroad = p.policy.groups.filter((x) => x.id !== gid && (x.role || "abroad") !== "ru");
    // кого перевести: у зарубежной — в зарубежную группу; у российской (выбор «Российские сайты», ru_via) — в другую
    // российскую или «с сервера напрямую» (ядро: reassign той же роли или direct)
    const refsTo = ru ? same.map((x) => ({ v: x.id, l: groupLabel(x.id) })).concat([{ v: "direct", l: t("ep.delRuDirect") }]) : abroad.map((x) => ({ v: x.id, l: groupLabel(x.id) }));
    const st = { to: same.length ? same[0].id : "main", reassign: refsTo.length ? refsTo[0].v : "main", need: null, err: "", drop: null };
    const fields = el("div", { class: "kk-stack" });
    // несохранённые правки группы (полоса «Изменений: N») отменятся вместе с ней — сказать до удаления (круг 1 №29б)
    const dirty = dirtyOf(gid) ? U.al("warning", t("ep.delDirty", { g: groupLabel(gid) }), "") : null;
    // у российской — свой текст: её ключи встают шагами другой российской группы, а не «на последний уровень» (круг 1)
    const lead = U.p(t(ru ? "ep.delGroupTextRu" : "ep.delGroupText", { g: groupLabel(gid) }));
    const d = K.openDialog({ icon: "trash-bin", title: t("ep.delGroupTitle", { g: groupLabel(gid) }), blocks: [lead, dirty, fields].filter(Boolean) });
    const drawFields = () => {
      const n = st.need, kids = [];
      // последняя российская группа с ключами (решение владельца 8а): удаляется вместе с ключами одним действием —
      // в окне список ключей (каждый можно открыть) и что будет: ключи уходят с сервера, российские сайты у выбравших
      // группу — с сервера напрямую. Подписка группы держит её ключи — сначала удалить подписку (сервер: need uses subs)
      if (st.drop) {
        lead.textContent = t("ep.delRuDropLead", { g: groupLabel(gid) });
        kids.push(U.al("warning", t("ep.delRuLastT", { g: groupLabel(gid) }), t("ep.delRuDropX")));
        kids.push(el("div", { class: "kk-dlg3__sec" }, el("span", { class: "kk-dlg3__h", text: K.tn("ep.delRuKeysN", st.drop.length) }),
          ...st.drop.map((id) => el("div", { class: "kk-dlg3__k" }, K.icon("router", 14), el("span", { class: "kk-dlg3__kn", text: t("ep.delRuKey", { name: exitName(id) }) }),
            U.btn(t("ep.delRuOpen"), "tertiary", () => { d.close(); openExit(id); }, { aria: t("ep.delRuOpenName", { name: exitName(id) }) })))));
        if (n && (n.uses || []).indexOf("subs") >= 0) kids.push(U.al("danger", t("ep.delRuSubs"), ""));
        else if (!n && st.err) kids.push(U.al("danger", st.err, "", { btns: [U.btn(t("kit.retry"), "tertiary", () => { st.err = ""; drawFields(); learn(); })] }));
        else if (!n) kids.push(el("div", { class: "gx-hint", role: "status", text: t("kit.counting") }));
      } else if (!n) kids.push(st.err ? U.al("danger", st.err, "", { btns: [U.btn(t("kit.retry"), "tertiary", () => { st.err = ""; drawFields(); learn(); })] }) : el("div", { class: "gx-hint", role: "status", text: t("kit.counting") }));
      else {
        const uses = n.uses || [];
        if (n.exits || uses.length) {
          kids.push(U.field(t("ep.delGroupTo"), U.select(same.map((x) => ({ v: x.id, l: groupLabel(x.id) })), st.to, (v) => { st.to = v; ca.refresh(); }, { aria: t("ep.delGroupTo") }),
            { hint: [n.exits ? K.tn("ep.delMovesN", n.exits.length) : "", uses.indexOf("tg_proxy") >= 0 ? t("ep.delTg") : "", uses.indexOf("new_exits") >= 0 ? t("ep.delNew") : "",
              uses.indexOf("subs") >= 0 ? t("ep.delSubs") : ""].filter(Boolean).join(" ") }));
        }
        if (n.refs) {
          const r = n.refs;
          kids.push(U.field(t("ep.delPeopleTo"), U.select(refsTo, st.reassign, (v) => { st.reassign = v; }, { aria: t("ep.delPeopleTo") }),
            { hint: [t("ep.delRefs", { u: (r.users || []).length, d: (r.devices || []).length }), r["default"] ? t("ep.delRefsDefault") : "",
              // 3.3.7.16 Ф2 (REV-3316-a2 П-4): путь на группу в шаблонах и группах пользователей перейдёт туда же
              ((r.templates || []).length || (r.ugroups || []).length) ? t("ep.delRefsLvl", { t: (r.templates || []).length, g: (r.ugroups || []).length }) : ""].filter(Boolean).join(" ") }));
        }
      }
      fields.replaceChildren(...kids);
      ca.refresh();
    };
    // последняя российская: второй прогон уже с exits=drop — что ещё нужно (кого перевести, подписка). ask=1 (пачка А):
    // «чего не хватает» сервер отвечает 200 {ask: {code, data}}, а не 409 — пробное удаление не пишет ошибку в консоль
    // браузера; ответ 409 прежнего вида тоже понятен (isNeed, isRuLast)
    const learnFrom = (e) => {
      if (isNeed(e)) st.need = e.data || {};
      else if (isRuLast(e) && !st.drop) { st.drop = e.data.exits.map(String); st.reassign = "direct"; drawFields(); return learn(); }
      else st.err = (e && e.message) || t("kit.failed");
      drawFields();
      return null;
    };
    const learn = () => K.API.groups.del(gid, Object.assign(st.drop ? { dry: 1, exits: "drop" } : { dry: 1 }, { ask: 1 })).then((res) => {
      const a = res && res.ask;
      if (a && (a.code === "need" || a.code === "ru_last")) return learnFrom({ status: 409, code: a.code, data: a.data || {} });
      st.need = {}; drawFields();
      return null;
    }, learnFrom);
    // вызов с параметрами: сервер просит ещё (ссылка появилась, пока окно открыто) — выбор дорисовывается
    const call = (extra) => withConsent((q) => K.API.groups.del(gid, q), Object.assign(delParams(st.need, st), extra), 1).catch((e) => {
      if (!isNeed(e)) throw e;
      st.need = mergeNeed(st.need, e.data); drawFields();
      const x = new Error(t("ep.delNeedMore")); x.status = 409; x.code = "object_changed"; x.data = {};
      throw x;
    });
    const label = () => t(st.drop ? "ep.delGroupKeys" : "ep.delGroup");
    let gname = "";                                      // имя группы в миг «Удалить» (тост «Группа «…» удалена»)
    const ca = Kit.confirmAction({ get label() { return label(); }, anywayLabel: t("ep.delGroupLow"), kind: "dsoft", md: true, del: true,
      // выходы уезжают в группу «Куда перенести» — как окно переноса (moveDialog): у группы-цели или у выхода группы
      // несохранённые правки (квота в листе выхода) — сначала сохранить или отменить
      dis: () => (!st.need ? t("kit.counting") : st.drop ? ((st.need.uses || []).indexOf("subs") >= 0 ? t("ep.delRuSubs") : st.drop.map(exUnsaved).find(Boolean) || "")
        : (st.need.exits && st.need.exits.length ? unsavedWhy(st.to) || st.need.exits.map(exUnsaved).find(Boolean) || "" : "")), readRev, reread,
      dry: () => call({ dry: 1 }).catch((e) => (Kit.errKind(e) === "changed" && st.need ? call({ dry: 1 }) : Promise.reject(e))),
      // имя для тоста — в миг нажатия: после записи (и проверки «применилось ли») группы в свежей политике уже нет
      run: (rev) => { gname = groupLabel(gid); return call({ rev }); },
      // у удаления с ключами — строка «Удалятся ключи: …» до строк «кто куда»
      impact: (res) => impact(st.drop ? [t("ep.delDropLine", { list: st.drop.map((id) => "«" + exitName(id) + "»").join(", ") })] : [])(res),
      // бэклог 3.3.7.18 (REV-3318-recheck-fix №3): связь оборвалась на записи (удаление с ключами через домен — xray
      // перезапускается в запросе) — группы нет в свежей политике: удалена (ключи уходят раньше группы, policy_ops)
      applied: () => K.load("policy").then(() => !groupOf(gid)),
      onDone: (res, how) => { const g = gname || groupLabel(gid), fresh = Promise.resolve(reread()); if (how === "ok" || how === "gone" || how === "applied") { delete forms[gid]; d.close(); if (how !== "gone") fresh.then(() => K.toast(t(st.drop ? "ep.groupDeletedKeys" : "ep.groupDeleted", { g }), movedText(how), "success")); } } });
    d.body.append(ca.el);
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
    const draw0 = drawFields;
    // подпись кнопки — «Удалить группу и ключи», когда стало известно, что это последняя российская
    st.redraw = () => { draw0(); const b = ca.el && ca.el.querySelector ? ca.el.querySelector("button") : null; if (b && st.drop && b.textContent === t("ep.delGroup")) b.lastChild.textContent = label(); };
    drawFields();
    learn().then(() => st.redraw && st.redraw());
  }
  // «Добавить выход…» в группу gid — выбор выхода другой группы; это перенос (POST …/move, сразу, с подтверждением)
  function addExitDialog(gid) {
    const p = pol();
    if (!p) return;
    // кандидаты — выходы других групп той же роли: российский ключ в зарубежную группу (и наоборот) — только через
    // «Перенести в группу…» с предупреждением о смене роли (сервер без confirm_role отвечает 409)
    const ru = (groupOf(gid) || {}).role === "ru";
    const cand = rows().filter((r) => r.group && r.group !== gid && r.hasPolicy !== false && (r.role === "ru") === ru);
    const st = { id: null };
    const ca = track(Kit.confirmAction({ label: t("ep.addHere", { g: groupLabel(gid) }), anywayLabel: t("ep.addHereLow"), md: true, kind: "tertiary",
      dis: () => (!st.id ? t("ep.pickExit") : unsavedWhy(gid, rowOf(st.id) && rowOf(st.id).group)), readRev, reread,
      dry: () => K.API.exits.move(st.id, { group: gid }, true), run: (rev) => withConsent((b) => K.API.exits.move(st.id, b), { group: gid, rev }),
      applied: movedTo(() => st.id, gid),
      impact: impact([t("ep.pinsMove")]), onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok" || how === "applied") { d.close(); fresh.then(() => K.toast(t("ep.moved", { name: exitName(st.id), g: groupLabel(gid) }), movedText(how), "success")); } } }));
    const list = cand.length ? radioLive(cand.map((r) => {
      const why = unsavedWhy(r.group);
      return { v: r.id, title: r.name, desc: t("ep.fromGroup", { g: groupLabel(r.group) }) + (why ? " · " + why : ""), chips: [stateChip(r)], dis: !!why };
    }), () => st.id, (v) => { st.id = v; ca.refresh(); }, { aria: t("ep.addExit") }) : U.p(t("ep.noCandidates"));
    const d = K.openDialog({ icon: "plus", title: t("ep.addExitTitle", { g: groupLabel(gid) }), blocks: [U.p(t("ep.addExitText")), list, ca.el], onClose: () => actionsLive.delete(ca) });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
  }
  // «Перенести в группу…» (T15 Q6, кадр 3.2): группы своей роли первыми, другой роли — ниже своим списком; своя
  // группа — «сейчас здесь, шаг 1», выбрать нельзя. Группа другой роли — жёлтое предупреждение о смене роли (состояние,
  // история и ожидаемая страна выхода начнутся заново, policy_ops.exit_move) и confirm_role: сервер без него отвечает
  // 409 даже на прогон «что изменится»
  function moveDialog(id) {
    const r = rowOf(id), p = pol();
    if (!r || !p) return;
    const cur = groupOf(r.group), mine = cur ? cur.role || "abroad" : (r.role === "ru" ? "ru" : "abroad");
    const st = { to: null };
    const toRole = () => { const g = st.to ? groupOf(st.to) : null; return g ? g.role || "abroad" : mine; };
    const body = () => (toRole() !== mine ? { group: st.to, confirm_role: true } : { group: st.to });
    const warn = el("div", { class: "kk-stack", "aria-live": "polite" });
    const drawWarn = () => {
      if (!st.to || toRole() === mine) { warn.replaceChildren(); return; }
      const g = groupLabel(st.to), word = (x) => t(x === "ru" ? "ep.roleWordRu" : "ep.roleWordAbroad");
      warn.replaceChildren(U.al("warning", t("ep.roleChangeT", { from: word(mine), to: word(toRole()) }),
        [t("ep.roleChangeReset", { name: r.name }), t(toRole() === "ru" ? "ep.roleChangeToRu" : "ep.roleChangeToAbroad", { g })].join(" ")));
    };
    const ca = track(Kit.confirmAction({ label: t("ep.moveBtn"), anywayLabel: t("ep.moveBtnLow"), md: true, kind: "tertiary",
      dis: () => (!st.to ? t("ep.pickGroup") : unsavedWhy(r.group, st.to) || exUnsaved(id)), readRev, reread,
      dry: () => K.API.exits.move(id, body(), true), run: (rev) => withConsent((b) => K.API.exits.move(id, b), Object.assign(body(), { rev })),
      applied: () => movedTo(id, st.to)(),
      impact: impact([t("ep.pinsMove")]), onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok" || how === "applied") { d.close(); fresh.then(() => K.toast(t("ep.moved", { name: r.name, g: groupLabel(st.to) }), movedText(how), "success")); } } }));
    const here = (g) => { const i = g.tiers.findIndex((x) => x.id === r.tier); return t("ep.moveHere", { s: i < 0 ? "" : g.role === "ru" ? t("ep.ru.stepN", { n: i + 1 }) : tierLabel(g.tiers[i], i) }).replace(/,\s*$/, ""); };
    const btns = [];
    const blocks = (mine === "ru" ? ["ru", "abroad"] : ["abroad", "ru"]).map((role) => {
      const gs = p.policy.groups.filter((g) => (g.role || "abroad") === role);
      if (!gs.length) return null;
      const items = gs.map((g) => {
        const why = g.id === r.group ? "" : unsavedWhy(g.id), n = exitsOfGroup(g).length;
        return { v: g.id, title: groupLabel(g.id), desc: g.id === r.group ? here(g) : why || (n ? K.tn("ep.exitsN", n) : t("ep.ru.noExits")), dis: g.id === r.group || !!why,
          chips: role === "ru" ? [K.domMark(12, "gx-chip gx-chip--tag")] : [] };
      });
      const list = U.radio(items.map((it) => ({ title: it.title, desc: it.desc, chips: it.chips, on: false, dis: it.dis, pick: () => {} })), { aria: t(role === "ru" ? "ep.moveRu" : "ep.moveAbroad") });
      Array.from(list.children).forEach((b, i) => {
        btns.push(b);
        b.addEventListener("click", () => {
          if (items[i].dis) return;
          st.to = items[i].v;
          btns.forEach((x) => x.setAttribute("aria-checked", String(x === b)));
          drawWarn(); ca.refresh();
        });
      });
      return el("div", { class: "kk-stack" }, el("span", { class: "kk-eg-l", text: t(role === "ru" ? "ep.moveRu" : "ep.moveAbroad") }), list);
    }).filter(Boolean);
    const any = p.policy.groups.some((g) => g.id !== r.group);
    const d = K.openDialog({ icon: "split", size: "560px", title: t("ep.moveTitle", { name: r.name }), sub: t("ep.moveText"),
      blocks: any ? blocks.concat([warn, ca.el]) : [U.p(t("ep.noTargets"))], onClose: () => actionsLive.delete(ca) });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
  }

  // «Убрать из группы» (круг 1 №29а). Выход всегда в какой-то группе (policy.place_new: зарубежный без группы сам
  // встаёт в «Основную», российский без группы трафика не получает): из зарубежной группы — перенос в «Основную»
  // (POST …/move, сразу, с подтверждением и сухим прогоном — как «Перенести в группу…»); из «Основной» и из российской
  // группы убрать некуда — окно говорит это и ведёт к переносу или к карточке ключа («Удалить ключ»)
  function removeDialog(id, gid) {
    const g = groupOf(gid), r = rowOf(id), name = exitName(id);
    if (!g) return;
    const ru = (g.role || "abroad") === "ru";
    if (gid === "main" || ru) {
      const d = K.openDialog({ icon: "split", title: t("ep.removeTitle", { name }), blocks: [U.p(t(ru ? "ep.removeRu" : "ep.removeMain", { g: groupLabel("main") }))] });
      d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }),
        U.btn(t("ep.details"), "tertiary", () => { d.close(); openExit(id); }, { md: true }),
        U.btn(t("ep.moveTo"), "primary", () => { d.close(); moveDialog(id); }, { md: true, dis: !r })]);
      return;
    }
    const ca = track(Kit.confirmAction({ label: t("ep.removeBtn"), anywayLabel: t("ep.removeBtnLow"), md: true, kind: "tertiary",
      dis: () => unsavedWhy(gid, "main") || exUnsaved(id), readRev, reread,
      dry: () => K.API.exits.move(id, { group: "main" }, true), run: (rev) => withConsent((b) => K.API.exits.move(id, b), { group: "main", rev }),
      applied: movedTo(id, "main"),
      impact: impact([t("ep.pinsMove")]), onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok" || how === "applied") { d.close(); fresh.then(() => K.toast(t("ep.moved", { name, g: groupLabel("main") }), movedText(how), "success")); } } }));
    const d = K.openDialog({ icon: "split", title: t("ep.removeTitle", { name }), blocks: [U.p(t("ep.removeText", { g: groupLabel(gid), main: groupLabel("main") })), ca.el],
      onClose: () => actionsLive.delete(ca) });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true })]);
  }

  // ── карточка «Тест скорости — общее на сервер» (своя форма с ver, без сухого прогона; SE §7.1, §7.9) ─────────────
  const SPEED_FIELDS = [["max_mb", 1, 100], ["max_s", 2, 30], ["budget_day_mb", 10, 10000], ["budget_month_gb", 1, 1000]];
  const speedForm = { base: null, draft: null, ver: null, sb: null, draw: null, err: "", open: false, loading: false, list: [], bad: {} };
  // несохранённое (вопрос при уходе, «Сохранить» вкладки): правки, красное поле (число вне границ черновик не меняет)
  // и список «Применить снова» после 409 — как count/dirty() его полосы
  const speedDirty = () => !!speedForm.base && (!same(speedForm.base, speedForm.draft) || Object.keys(speedForm.bad || {}).length > 0
    || (speedForm.list || []).length > 0);
  // круг 1 Т1: карточка живёт в «Настройки › Проверка сервера» (app.js берёт её экспортом части); там раскрыта сразу
  function speedCard(o) {
    if (o && o.open && !speedForm.open) { speedForm.open = true; if (!speedForm.base) loadSpeed(() => (speedForm.draw ? speedForm.draw() : null)); }
    const box = el("section", { class: "gx-card kk-eg-card", "data-find": "settings.speedtest" });
    // полоса «Сохранить» одна на форму и живёт дольше карточки (вкладка собирается заново при каждом входе) — она
    // зовёт перерисовку текущей карточки (speedForm.draw), а не той, при которой создана (REV-s1-t8-2 С-1)
    const draw = () => {
      const s = speedForm;
      if (s.draw !== draw && s.draw && !box.isConnected) { s.draw(); return; }
      // свёрнутой строкой, как группы (UI-A2): шапка-кнопка, тело — под ней
      const head = foldHead({ key: "egh:speed", icon: "chart-column", title: t("ep.speedCard"), meta: t("ep.speedCardD"), open: s.open, controls: "eg-b-speed",
        onToggle: () => { s.open = !s.open; if (s.open && !s.base) loadSpeed(draw); draw(); focusIn(box, ".kk-eg-tog"); syncAccent(); } });
      box.classList.toggle("is-open", s.open);
      const kids = [];
      if (s.open) {
        if (s.err) kids.push(U.al("danger", s.err, ""));
        else if (!s.draft) kids.push(U.skel(2));
        else {
          // красное поле (число вне границ черновик не меняет) помнит набранное: карточку свернули и раскрыли или
          // собрали заново — набранное и красная рамка на месте, «Сохранить» неактивна (REV-s1-t8m З-2)
          s.bad = s.bad || {};
          SPEED_FIELDS.forEach(([k, min, max]) => {
            const raw = Object.prototype.hasOwnProperty.call(s.bad, k);
            const inp = numIn(raw ? s.bad[k] : s.draft[k], min, max, t("ep.sp." + k), (v) => { if (v !== null) { s.draft[k] = v; delete s.bad[k]; } else s.bad[k] = inp.value; s.sb.update(); syncAccent(); });
            if (raw) inp.setAttribute("aria-invalid", "true");
            kids.push(U.field(t("ep.sp." + k), inp, { hint: t("ep.spH." + k) }));
          });
          kids.push(swLive(t("ep.sp.only_quiet"), t("ep.spH.only_quiet"), () => !!s.draft.only_quiet, (v) => { s.draft.only_quiet = v; s.sb.update(); syncAccent(); }, { last: true }));
          // число вне границ — правка (полоса видна) и «Сохранить» неактивна; шлются только изменённые ключи; 409 —
          // перекладка (Kit.rebaseModel): чужая правка других ключей — молча, тех же — свежие данные и «Применить снова»
          if (!s.sb) s.sb = Kit.saveBar({ count: () => Kit.dirtyKeys(s.base, s.draft, SPEED_KEYS).length + Object.keys(s.bad || {}).filter((k) => same(s.draft[k], s.base[k])).length,
            valid: () => !Object.keys(s.bad || {}).length,
            impact: () => [t("ep.spImpact")],
            onSave: () => { const b = { ver: s.ver }; Kit.dirtyKeys(s.base, s.draft, SPEED_KEYS).forEach((k) => { b[k] = s.draft[k]; }); return K.API.probesSpeed.put(b); },
            onCancel: () => { s.draft = copy(s.base); s.list = []; s.bad = {}; s.draw(); },
            onSaved: (res, how) => { if (how === "ok" && res) { s.base = pickSpeed(res); s.draft = copy(s.base); s.ver = res.ver; s.list = []; s.bad = {}; K.toast(t("ep.spSaved"), "", "success"); s.draw(); } },
            onConflict: () => loadSpeed(() => s.draw(), true).then((r) => (r && r.mode === "list" ? { mode: "list", listText: t("ep.spChanged") } : { mode: "silent" })),
            list: () => (s.list || []).map((ed) => ({ text: t("ep.editLine", { what: t("ep.sp." + ed.key) + " — " + (ed.key === "only_quiet" ? t(ed.mine ? "ep.on" : "ep.off") : ed.mine) }),
              apply: () => { s.draft = Kit.applyAgain(s.draft, ed); s.list = s.list.filter((x) => x !== ed); s.draw(); } })) });
          kids.push(s.sb.el);
          if (s.list && s.list.length) s.sb.setList(t("ep.spChanged")); else s.sb.update();
        }
      }
      box.replaceChildren(head, el("div", { class: "kk-eg-body kk-eg-body--form", id: "eg-b-speed", hidden: !s.open }, ...kids));
      syncAccent();
    };
    speedForm.draw = draw;
    draw();
    return box;
  }
  const pickSpeed = (j) => ({ max_mb: j.max_mb, max_s: j.max_s, only_quiet: !!j.only_quiet, budget_day_mb: j.budget_day_mb, budget_month_gb: j.budget_month_gb });
  const SPEED_KEYS = ["max_mb", "max_s", "only_quiet", "budget_day_mb", "budget_month_gb"];
  function loadSpeed(draw, keepDraft) {
    return K.API.probesSpeed.get().then((j) => {
      const fresh = pickSpeed(j), sf = speedForm;
      let r = { mode: "silent" };
      sf.ver = j.ver; sf.err = "";
      if (keepDraft && sf.draft && sf.base) {
        r = Kit.rebaseModel(sf.base, sf.draft, fresh, Kit.dirtyKeys(sf.base, sf.draft, SPEED_KEYS));   // поля независимы
        sf.draft = r.draft; sf.list = r.mode === "list" ? r.edits : [];
      } else { sf.draft = copy(fresh); sf.list = []; sf.bad = {}; }
      sf.base = fresh; draw();
      return r;
    }, (e) => { speedForm.err = (e && e.message) || t("kit.failed"); draw(); return null; });
  }

  // ── вкладка «Группы» ───────────────────────────────────────────────────────────────────────────────────────────
  let cardsBox = null;
  const isRuForm = (gid) => !!forms[gid] && (forms[gid].base.role || "abroad") === "ru";
  // карточки своей роли: группы политики и формы с правками, удалённые в другом месте («Уже удалено», до «Закрыть»)
  function cardsOf(p, ru) {
    syncForms();
    const ids = p.policy.groups.map((g) => g.id);
    Object.keys(forms).forEach((gid) => { if (ids.indexOf(gid) < 0 && !forms[gid].gone) delete forms[gid]; });
    // группы свёрнуты, пока их не раскрыли (UI-A2: список групп — в один экран 1440×900); раскрытые — помнит open
    const kids = p.policy.groups.filter((g) => ((g.role || "abroad") === "ru") === ru).map((g) => { formOf(g, p.rev); return groupCard(g.id); });
    Object.keys(forms).filter((gid) => ids.indexOf(gid) < 0 && forms[gid].gone && isRuForm(gid) === ru).forEach((gid) => kids.push(groupCard(gid)));
    return kids;
  }
  // обе части: «Группы» (зарубежные) и «Российские группы» — какая на экране
  function renderAll() {
    const p = pol();
    if (!p) return;
    // фоновое обновление переставило строки — они переезжают плавно (flipPrep); после перерисовки блока ядра (микрозадача)
    const play = cardsBox && cardsBox.isConnected ? flipPrep(cardsBox) : null, back = cardsBox ? focusKeep(cardsBox) : null;
    if (cardsBox) cardsBox.replaceChildren(...cardsOf(p, false).concat([ruLinkRow()]).filter(Boolean));
    if (cardsBox) cardsBox.querySelectorAll(".ko-blk").forEach(koFit);        // built detached — measure now
    if (back) back();
    if (play) Promise.resolve().then(play);
    renderRuCards();
  }
  // фокус в карточках (↑↓ строки уровня, «⋯», «Вернуть»): cardsBox живёт между перерисовками, и build() блока ядра
  // заменяет его детей раньше, чем ядро запомнит фокус (blkUpdate → rowFocus), — фокус падал в body (решение владельца
  // 03.11: фоновое обновление фокус не сбрасывает). Возвращается на кнопку с той же подписью в ряду с тем же ключом
  function focusKeep(box) {
    const ae = typeof document !== "undefined" ? document.activeElement : null;
    if (!ae || ae === box || !box.contains(ae)) return null;
    const row = ae.closest("[data-hold-row]"), key = row ? row.getAttribute("data-hold-row") : "";
    const tag = ae.tagName, label = ae.getAttribute("aria-label") || ae.textContent;
    return () => {
      if (!key || (document.activeElement === ae && ae.isConnected)) return;
      const nr = box.querySelector('[data-hold-row="' + CSS.escape(key) + '"]');
      const twin = nr ? Array.from(nr.querySelectorAll(tag)).find((x) => (x.getAttribute("aria-label") || x.textContent) === label) : null;
      if (twin && (!document.activeElement || document.activeElement === document.body)) twin.focus({ preventScroll: true });
    };
  }
  // ── q33: встроенные интерактивные мини-схемы (уровни 1→2→3 и финальные режимы балансировки) + Q6 плеер ──
  const SVG_NS = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs, ...kids) {
    const n = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach((k) => { if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, String(attrs[k])); });
    kids.filter((x) => x !== null && x !== undefined).forEach((x) => n.append(typeof x === "string" ? document.createTextNode(x) : x));
    return n;
  }
  function tiersSchemeSvg(step) {
    // step: 0 = normal (Tier 1 active), 1 = failover (Tier 1 down -> Tier 2 active), 2 = return (Tier 1 active again)
    const activeTier = step === 1 ? 2 : 1;
    const t1Down = step === 1;
    const box = (x, y, w, h, stroke, fill, title, subText) => svgEl("g", {},
      svgEl("rect", { x, y, width: w, height: h, rx: 10, fill, "fill-opacity": "0.14", stroke, "stroke-width": "1.75" }),
      svgEl("text", { x: x + w / 2, y: y + (subText ? 20 : 28), "text-anchor": "middle", fill: "currentColor", "font-size": "12", "font-weight": "600" }, title),
      subText ? svgEl("text", { x: x + w / 2, y: y + 36, "text-anchor": "middle", fill: stroke, "font-size": "10.5", "font-weight": "600" }, subText) : null);
    const tierCol = (n) => (n === 1 && t1Down ? "#ef4444" : n === activeTier ? "#10b981" : "#94a3b8");
    const tierSt = (n) => (n === 1 && t1Down ? t("ep.ord.st.down") : n === activeTier ? t("ep.ord.st.active") : t("ep.ord.st.standby"));
    const lineTo = (y, active, down) => svgEl("path", {
      d: "M 136 96 C 170 96, 174 " + y + ", 210 " + y,
      fill: "none", stroke: down ? "#ef4444" : active ? "#10b981" : "#94a3b8",
      "stroke-width": active ? "3" : "1.5", "stroke-dasharray": active ? null : "4 4", opacity: active ? "1" : "0.6" });
    const lineOut = (y, active) => svgEl("path", {
      d: "M 366 " + y + " C 402 " + y + ", 406 96, 438 96",
      fill: "none", stroke: active ? "#10b981" : "#94a3b8",
      "stroke-width": active ? "3" : "1.5", "stroke-dasharray": active ? null : "4 4", opacity: active ? "1" : "0.55" });
    return svgEl("svg", { viewBox: "0 0 560 192", width: "100%", role: "img", "aria-label": t("ep.schemeTabTiers") },
      lineTo(36, activeTier === 1, t1Down),
      lineTo(96, activeTier === 2, false),
      lineTo(156, activeTier === 3, false),
      lineOut(36, activeTier === 1),
      lineOut(96, activeTier === 2),
      lineOut(156, activeTier === 3),
      box(16, 70, 120, 52, "#6366f1", "#6366f1", t("ep.schemeSvgUsers"), step === 2 ? t("ep.schemeHoldOk") : ""),
      box(210, 12, 156, 46, tierCol(1), tierCol(1), t("ep.schemeSvgT1"), tierSt(1)),
      box(210, 73, 156, 46, tierCol(2), tierCol(2), t("ep.schemeSvgT2"), tierSt(2)),
      box(210, 134, 156, 46, tierCol(3), tierCol(3), t("ep.schemeSvgT3"), tierSt(3)),
      box(438, 70, 106, 52, "#10b981", "#10b981", t("ep.schemeSvgOut"), ""));
  }
  function balSchemeSvg(mode) {
    const cfg = {
      best_rtt: [
        { name: t("ep.schemeSvgExA"), m: t("ep.ms", { n: 22 }) + " · 0%", pick: true },
        { name: t("ep.schemeSvgExB"), m: t("ep.ms", { n: 145 }) + " · 12%", pick: false },
        { name: t("ep.schemeSvgExC"), m: t("ep.ms", { n: 28 }) + " · 0%", pick: true },
      ],
      least_conn: [
        { name: t("ep.schemeSvgExA"), m: t("ep.schemeBalConns", { n: 5 }), pick: false },
        { name: t("ep.schemeSvgExB"), m: t("ep.schemeBalConns", { n: 1 }), pick: true },
        { name: t("ep.schemeSvgExC"), m: t("ep.schemeBalConns", { n: 4 }), pick: false },
      ],
      even: [
        { name: t("ep.schemeSvgExA"), m: "33%", pick: true },
        { name: t("ep.schemeSvgExB"), m: "33%", pick: true },
        { name: t("ep.schemeSvgExC"), m: "33%", pick: true },
      ],
      capacity: [
        { name: t("ep.schemeSvgExA"), m: t("ep.mbps", { n: 200 }) + " · 57%", pick: true },
        { name: t("ep.schemeSvgExB"), m: t("ep.mbps", { n: 100 }) + " · 29%", pick: true },
        { name: t("ep.schemeSvgExC"), m: t("ep.mbps", { n: 50 }) + " · 14%", pick: false },
      ],
      weights: [
        { name: t("ep.schemeSvgExA"), m: "× 3 · 60%", pick: true },
        { name: t("ep.schemeSvgExB"), m: "× 1 · 20%", pick: true },
        { name: t("ep.schemeSvgExC"), m: "× 1 · 20%", pick: true },
      ],
    };
    const rowsN = cfg[mode] || cfg.best_rtt;
    const ys = [36, 96, 156];
    const kids = [];
    rowsN.forEach((it, i) => {
      const y = ys[i], col = it.pick ? "#10b981" : "#94a3b8";
      kids.push(svgEl("path", { d: "M 140 96 C 176 96, 180 " + y + ", 214 " + y, fill: "none", stroke: col,
        "stroke-width": it.pick ? "2.75" : "1.4", "stroke-dasharray": it.pick ? null : "4 4", opacity: it.pick ? "1" : "0.55" }));
      kids.push(svgEl("rect", { x: 214, y: y - 23, width: 224, height: 46, rx: 10, fill: col, "fill-opacity": "0.14", stroke: col, "stroke-width": it.pick ? "1.75" : "1.2" }));
      kids.push(svgEl("text", { x: 228, y: y - 4, fill: "currentColor", "font-size": "12", "font-weight": "600" }, it.name));
      kids.push(svgEl("text", { x: 228, y: y + 13, fill: "currentColor", opacity: "0.78", "font-size": "10.5" }, it.m));
      if (it.pick) kids.push(svgEl("text", { x: 424, y: y + 4, "text-anchor": "end", fill: "#10b981", "font-size": "10.5", "font-weight": "600" }, t("ep.schemeBalPick")));
    });
    kids.push(svgEl("rect", { x: 16, y: 70, width: 124, height: 52, rx: 10, fill: "#6366f1", "fill-opacity": "0.14", stroke: "#6366f1", "stroke-width": "1.75" }));
    kids.push(svgEl("text", { x: 78, y: 92, "text-anchor": "middle", fill: "currentColor", "font-size": "12", "font-weight": "600" }, t("ep.schemeSvgUsers")));
    kids.push(svgEl("text", { x: 78, y: 109, "text-anchor": "middle", fill: "#6366f1", "font-size": "10.5", "font-weight": "600" }, t("ep.method." + mode)));
    return svgEl("svg", { viewBox: "0 0 460 192", width: "100%", role: "img", "aria-label": t("ep.schemeTabBal") }, ...kids);
  }
  function mediaUrl(u) {
    if (!u || typeof u !== "string") return null;
    const s = u.trim();
    if (!s || /^[a-z][a-z0-9+.-]*:/i.test(s) || s.startsWith("//")) return null;
    const b = typeof K.base === "string" && K.base ? K.base : "/";
    return (b.endsWith("/") ? b : b + "/") + s.replace(/^\/+/, "");
  }
  function openSchemeViewer(initialTab) {
    const st = { tab: initialTab === "balancer" ? "balancer" : "tiers", step: 0, mode: "best_rtt", playing: false, timer: null, clips: [] };
    const tabsHost = el("div"), content = el("div", { class: "kk-stack" });
    const stopPlay = () => { if (st.timer) { clearTimeout(st.timer); st.timer = null; } st.playing = false; };
    const tickPlay = () => { if (!st.playing) return; st.step = (st.step + 1) % 3; draw(); if (st.playing) st.timer = setTimeout(tickPlay, 2200); };
    const balDesc = { best_rtt: "ep.schemeBalSmart", least_conn: "ep.schemeBalConn", even: "ep.schemeBalEven", capacity: "ep.schemeBalCap", weights: "ep.schemeBalW" };
    const stepDesc = ["ep.schemeT1D", "ep.schemeT2D", "ep.schemeT3D"];
    const readyClips = () => (st.clips || []).filter((c) => c && c.ready === true && Array.isArray(c.sources) && c.sources.length > 0);
    const draw = () => {
      const rclips = readyClips();
      const tabs = [
        { label: t("ep.schemeTabTiers"), on: st.tab === "tiers", pick: () => { st.tab = "tiers"; draw(); } },
        { label: t("ep.schemeTabBal"), on: st.tab === "balancer", pick: () => { stopPlay(); st.tab = "balancer"; draw(); } },
      ];
      if (rclips.length) tabs.push({ label: t("ep.schemeTabVid"), on: st.tab === "video", pick: () => { stopPlay(); st.tab = "video"; draw(); } });
      tabsHost.replaceChildren(U.seg(tabs, { tabs: true, full: true, aria: t("ep.schemeTitle") }));
      if (st.tab === "tiers") {
        const stepsSeg = U.seg([
          { label: t("ep.schemeStep1"), on: st.step === 0, pick: () => { stopPlay(); st.step = 0; draw(); } },
          { label: t("ep.schemeStep2"), on: st.step === 1, pick: () => { stopPlay(); st.step = 1; draw(); } },
          { label: t("ep.schemeStep3"), on: st.step === 2, pick: () => { stopPlay(); st.step = 2; draw(); } },
        ], { aria: t("ep.schemeTabTiers") });
        const playBtn = U.btn(t(st.playing ? "ep.schemeStop" : "ep.schemePlay"), "tertiary", () => {
          if (st.playing) { stopPlay(); draw(); return; }
          st.playing = true;
          st.timer = setTimeout(tickPlay, 2200);
          draw();
        }, { icon: st.playing ? "xmark" : "play" });
        content.replaceChildren(
          el("div", { class: "kk-eg-acts" }, stepsSeg, playBtn),
          el("div", { class: "gx-card" }, tiersSchemeSvg(st.step)),
          el("p", { class: "gx-hint", text: t(stepDesc[st.step]) }),
          !rclips.length ? el("p", { class: "gx-desc", text: t("ep.schemeVidOff") }) : null);
      } else if (st.tab === "balancer") {
        const modeBar = el("div", { class: "gx-quick", role: "group", "aria-label": t("ep.schemeTabBal") },
          ["best_rtt", "least_conn", "even", "capacity", "weights"].map((m) => {
            const b = el("button", { type: "button", "aria-pressed": String(st.mode === m), text: t("ep.method." + m) });
            b.addEventListener("click", () => { st.mode = m; draw(); });
            return b;
          }));
        content.replaceChildren(
          modeBar,
          el("div", { class: "gx-card" }, balSchemeSvg(st.mode)),
          el("p", { class: "gx-hint", text: t(balDesc[st.mode] || "ep.schemeBalSmart") }));
      } else if (rclips.length) {
        const c = rclips[0];
        const vid = el("video", { controls: true, playsinline: true, preload: "metadata", poster: mediaUrl(c.poster) });
        c.sources.forEach((s) => {
          const src = mediaUrl(s && s.src);
          if (src) vid.append(el("source", { src, type: s.type }));
        });
        content.replaceChildren(el("b", { text: c.title || t("ep.schemeTabVid") }), vid);
      }
    };
    draw();
    const d = K.openDialog({ icon: "play", size: "640px", title: t("ep.schemeTitle"), blocks: [tabsHost, content], onClose: stopPlay });
    d.setFoot([U.btn(t("c.close"), "tertiary", () => d.close(), { md: true })]);
    gwMediaReq("exits").then((res) => {
      if (res && Array.isArray(res.clips)) { st.clips = res.clips; if (d && d.body && d.body.isConnected) draw(); }
    }, () => null);
  }
  // «Российские группы» — строкой-ссылкой внизу «Групп» (макет it1 Д3 Г1–Г3): число и наборы, переход в свою часть
  function ruLinkRow() {
    const gs = ruGroups();
    if (!gs.length) return null;
    const ruName = (g) => { const k = ruPresetKey(g); return k === "custom" ? t("ep.preset.custom") : t("ep.presetRu." + k); };
    const sets = gs.map(ruName).filter((x, i, a) => a.indexOf(x) === i).map((x) => "«" + x + "»").join(", ");
    const a = el("a", { class: "gx-card kk-g2__ru", href: "#exits?tab=ru", "data-find": "exits.groups.ruLink" },
      K.domMark(18, "kk-flag", { deco: true }),
      el("span", { class: "kk-grp__b" }, el("span", { class: "kk-g2__rt" }, el("b", { text: t("ep.ruLinkT") }), U.chip(gs.length + " · " + sets, "", { nodot: true })),
        el("span", { class: "kk-g2__rs", text: t("ep.ruLinkD") })), K.icon("chevron-right", 16));
    a.addEventListener("click", (ev) => { ev.preventDefault(); K.goNav("exits", { tab: "ru" }); });
    return a;
  }
  // владелец 14.11: ответ списка нод kaskad_v6 === false (ядро панели: R.nodes.data.v6no) — у нод есть выходы по IPv6, а
  // у этого сервера IPv6 нет
  const k6No = () => { const R = K.R.nodes; return !!(R && R.loaded && !R.missing && R.data && R.data.v6no); };
  function build(root) {
    cardsBox = el("div", { class: "kk-eg-cards" });
    const top = K.blk(() => ({ st: K.R.policy.loaded ? (K.R.policy.missing ? "missing" : "ready") : K.R.policy.error ? "error" : "loading",
      rev: pol() ? pol().rev : null, sig: pol() ? JSON.stringify(pol().policy) : "", ex: rows().map((r) => [r.id, r.name, r.proto, r.udp, r.udpStatus, r.pstate, r.group, r.tier, r.rttMs, r.httpRankMs, r.udpTransport, r.rankLossPct, r.enabled, r.filtered]),
      rk: ranksSig(), sq: sqSig(), sp: rows().map((r) => [r.id, r.speed, r.rulesOn, r.stateSince, r.devices, r.rttNorm]), k6: k6No() }), (v) => {
      if (v.st === "loading") return K.Tpl.state("loading", { rows: 3, card: true });
      if (v.st === "error") return K.Tpl.state("error", { text: K.R.policy.error ? K.R.policy.error.message : "", onRetry: () => K.loadAll(["policy"]) });
      if (v.st === "missing") return K.Tpl.state("empty", { icon: "pool", title: t("ep.missingT"), text: t("ep.missing") });
      const p = pol();
      const out = [];
      const main = p.policy.groups.find((g) => g.id === "main");
      if (!p.policy.hint_seen && main && main.preset === "compat") {
        // «Что изменится» помнит hintMoreOpen: живая перерисовка (отклик выходов) не прячет открытый текст
        const more = el("div", { class: "gx-hint", id: "eg-hint-more", hidden: !hintMoreOpen, text: t("ep.hintMore") });
        const why = U.btn(t("kit.what"), "ghost", () => { hintMoreOpen = !hintMoreOpen; more.hidden = !hintMoreOpen; why.setAttribute("aria-expanded", String(hintMoreOpen)); });
        why.setAttribute("aria-expanded", String(hintMoreOpen)); why.setAttribute("aria-controls", "eg-hint-more");
        out.push(el("div", { class: "gx-al gx-al--plain gx-al--card kk-eg-hint", role: "status", "data-hold-row": "egt:hint" },
          el("div", { class: "kk-eg-hint__t" }, el("b", { text: t("ep.hintT") }), el("span", { text: t("ep.hint") }), more),
          el("div", { class: "kk-eg-acts" }, stdBtn("main", accentOf("hint") ? "primary" : "tertiary", "hint"), U.btn(t("ep.hintKeep"), "tertiary", hintDismiss), why)));
      }
      // «+ Группа» — акцентная, только когда на экране нет другой акцентной кнопки (accentOf)
      const head = K.Tpl.head({ title: t("ep.title"), text: t("ep.text") });
      const probeBtn = U.btn(t("ep.probeBtn"), "tertiary", () => openProbeTargetsDialog(), { md: true, icon: "sliders" });
      probeBtn.setAttribute("data-probe-btn", "1");
      const schemeBtn = U.btn(t("ep.schemeBtn"), "tertiary", () => openSchemeViewer("tiers"), { md: true, icon: "play" });
      const add = U.btn(t("ep.addGroup"), accentOf("add") ? "primary" : "tertiary", () => addGroupDialog(), { md: true, icon: "plus" });
      add.dataset.egAcc = "add";
      head.append(el("div", { class: "gx-card__acts", "data-hold-row": "egt:add" }, probeBtn, schemeBtn, add));
      out.push(head);
      // у сервера Kaskad нет IPv6, а у нод есть выходы по IPv6: уровень IPv6 пропускается, устройства идут по IPv4
      if (v.k6) out.push(U.al("warning", t("ep.k6T"), t("ep.k6B"), { role: "status" }));
      renderAll();
      out.push(cardsBox);
      return out;
    });
    root.append(top);
    // «Измерить скорость всех»: идёт ли очередь (её видно и после ухода со страницы); дальше — по отпечатку раз в 10 с
    sqLoad();
    if (SQ.off) SQ.off();
    SQ.off = K.fpSub ? K.fpSub((parts) => { if (parts.indexOf("speedq") >= 0 && !SQ.timer) sqLoad(); }) : null;
    const n = K.navState();
    if (n.focus && /^e-[0-9a-f]{10}$/.test(n.focus) && n.open === "exit") setTimeout(() => openExit(n.focus), 0);
    if (n.focus && /^(main|g-[0-9a-f]{6})$/.test(n.focus)) K.loadAll(["policy"]).then(() => focusGroup(n.focus));
    // #exits?tab=groups&open=rule — форма первого условия первой группы с условиями (ссылка и проверка вёрстки)
    if (n.open === "rule") K.loadAll(["policy"]).then(() => {
      const p = pol(), g = p ? p.policy.groups.find((x) => x.rules.length) : null;
      if (!g) return;
      open[g.id] = true; RULE_OPEN[g.id] = g.rules[0].id; formOf(g, p.rev); renderAll();
    });
  }

  // карточка группы раскрыта, прокручена в вид и подсвечена (как ?focus= ядра: класс is-found на 2 с), фокус — на ней
  // форма, которую «Сохранить» из вопроса при уходе не сохранила: раскрыть и прокрутить к ней (деталь выхода открыта сама)
  function showFailed(what) {
    if (what === "exit") return;
    focusGroup(what);
  }
  function focusGroup(gid) {
    const g0 = groupOf(gid), ru = !!g0 && (g0.role || "abroad") === "ru";
    if (ru && !(ruBox && ruBox.isConnected)) { K.goNav("exits", { tab: "ru", focus: gid }); return; }
    const box = ru ? ruCardsBox : cardsBox;
    if (!box || !g0) return;
    open[gid] = true;
    if (ru) renderRu(); else renderAll();                // часть РФ — блок собран заново (политика уже прочитана)
    const c = box.querySelector('[data-find="exits.group.' + CSS.escape(gid) + '"]');
    if (!c) return;
    c.classList.add("is-found");
    c.setAttribute("tabindex", "-1");
    setTimeout(() => c.classList.remove("is-found"), 2000);
    try { c.scrollIntoView({ block: "start" }); c.focus({ preventScroll: true }); } catch (e) { /* старый браузер */ }
  }

  // ── деталь выхода (боковая панель; SE §7.3) ─────────────────────────────────────────────────────────────────────
  const RANGES = [["1d", "ep.r1d"], ["7d", "ep.r7d"], ["90d", "ep.r90d"]];
  const timeOf = (ts) => K.fmtTs(ts);
  const hhmm = (ts) => { try { return new Date(ts * 1000).toLocaleTimeString(K.lang === "en" ? "en-GB" : "ru-RU", { hour: "2-digit", minute: "2-digit" }); } catch (e) { return ""; } };
  // Причина состояния (снимок health: dead, disabled, maintenance, manual_standby, quota, country, unstable, rule:<id> →
  // {code: rule, args: {rule}}) и причина перехода (health._why_word: manual, sub_confirm, rule:<id>, …) — один словарь:
  // условие называется своим пересказом из политики группы выхода; неизвестный код — без текста
  const WHY_ALIAS = { manual: "manual_standby", maintenance: "manual_maintenance" };
  function whyText(prefix, code, args, gid) {
    let c = String(code || ""), a = args || {};
    if (c.indexOf("rule:") === 0) { a = { rule: c.slice(5) }; c = "rule"; }
    c = WHY_ALIAS[c] || c;
    if (c === "rule") {
      const g = groupOf(gid), rl = g ? g.rules.find((x) => x.id === a.rule) : null;
      return t(prefix + "rule", { r: rl ? ruleText(rl) : String(a.rule || "") });
    }
    return has(prefix + c) ? t(prefix + c, a) : "";
  }
  function reasonText(r) {
    // строже всего — первая по порядку снимка: упал, выключен, обслуживание, квота, страна, запас, нестабилен, правило, фильтрация
    const order = ["dead", "disabled", "maintenance", "quota", "country", "manual_standby", "unstable", "rule", "filtered"];
    const why = r.reasons.slice().sort((x, y) => (order.indexOf(x.code) + 1 || 99) - (order.indexOf(y.code) + 1 || 99))[0];
    if (!why) return "";
    if (why.code === "manual_standby" && r.manualWhy === "sub_confirm") return t("ep.why.sub_confirm");
    return whyText("ep.why.", why.code, why.args, r.group);
  }
  // метки карточки из полей (SE §7.9, правка 5): «отвечает снова · …», «нестабилен · до …», «в запасе — подтвердите»
  function marks(r) {
    const out = [];
    if (r.recovering) out.push(U.chip(t("ep.recovering", { t: r.offUntil ? hhmm(r.offUntil) : "—" }), "warning"));
    if (r.unstable) out.push(U.chip(t("ep.unstable", { t: r.unstableUntil ? hhmm(r.unstableUntil) : "—" }), "warning"));
    if (r.filtered && r.role !== "ru" && r.enabled !== false && r.state === "alive") out.push(U.chip(t("ep.filtered"), "warning"));
    if (r.manualWhy === "sub_confirm") out.push(U.chip(t("ep.subConfirm"), "warning"));
    if (exitMuteOf(r.id)) out.push(U.chip(t("ep.mutedMark"), "default", { nodot: true }));
    return out;
  }
  function quotaBlock(r) {
    const q = r.quota;
    if (!q) return null;
    const pct = Math.max(0, Math.min(100, q.pct || 0));
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    bar.setAttribute("viewBox", "0 0 100 6"); bar.setAttribute("preserveAspectRatio", "none"); bar.setAttribute("class", "kk-eg-qbar"); bar.setAttribute("aria-hidden", "true");
    const bg = document.createElementNS("http://www.w3.org/2000/svg", "rect"); bg.setAttribute("class", "kk-eg-qbar__bg"); bg.setAttribute("width", "100"); bg.setAttribute("height", "6"); bg.setAttribute("rx", "3");
    const fg = document.createElementNS("http://www.w3.org/2000/svg", "rect"); fg.setAttribute("class", "kk-eg-qbar__fg" + (pct >= (q.warnPct || 80) ? " is-warn" : "")); fg.setAttribute("width", String(pct)); fg.setAttribute("height", "6"); fg.setAttribute("rx", "3");
    bar.append(bg, fg);
    const kids = [sub(t("ep.quota"), ""), el("div", { class: "kk-eg-kv" }, el("span", { text: t("ep.quotaUsed", { u: K.fmtNum1(q.usedGb), l: K.fmtInt(q.limitGb) }) }), el("span", { class: "gx-desc", text: q.reset ? t("ep.quotaReset", { d: q.reset }) : "" })), bar,
      el("div", { class: "gx-hint", text: tk("ep.quotaAction.", q.action) })];
    if (q.pausedUntil) kids.push(U.al("warning", t("ep.quotaPaused", { d: q.pausedUntil }), ""));
    kids.push(el("div", { class: "gx-hint", text: t("ep.quotaHonest") }));
    return el("div", { class: "kk-eg-blk" }, ...kids);
  }
  // Графики — по ширине места (подписи осей 11 px на любой ширине, T8m): ширина известна, только когда блок стоит в
  // листе, и меняется — лист открыт на компьютере и окно сузили до 390, поворот телефона, ответ истории пришёл раньше
  // вёрстки (ширина 0 → график по 600, подписи 8,8 px на 390). onWidth(fn): fn() при смене ширины места на 8 px и больше;
  // блок ушёл из страницы — наблюдение снято
  function onWidth(n, fn) {
    if (typeof ResizeObserver !== "function") return;
    let w = n.clientWidth || 0, seen = false;
    const ro = new ResizeObserver(() => {
      if (n.isConnected) seen = true;
      else if (seen) { ro.disconnect(); return; }
      const now = n.clientWidth || 0;
      if (now && Math.abs(now - w) >= 8) { w = now; fn(); }
    });
    ro.observe(n);
  }
  // ответ AmneziaWG меряется раз в 2–5 мин (m1 держит строки трафика/состояния каждую минуту, но rtt_med там null):
  // как xnJoin на Сводке, внутренние пустые минуты живого выхода (ok / degraded / standby, без «off» и без > 2 пустых
  // шагов подряд) опускаем, сохраняя концы ряда pts[0]/pts[last] (единая ось ts0..ts1 со строкой «Состояние» и трафиком)
  function rttPointsOf(pts, c, lossCol, step, states) {
    if (!Array.isArray(pts) || pts.length < 3 || !(c > 0)) return pts;
    const S = Array.isArray(states) ? states : [], sStep = step > 0 ? step : 60, drop = [];
    const has = (v) => typeof v === "number" && isFinite(v);
    let si = 0;
    const stAt = (ts) => {
      while (si < S.length && S[si][1] <= ts) si++;
      const s = si < S.length ? S[si] : null;
      return s && s[0] <= ts && ts < s[1] ? s[2] : null;
    };
    for (let i = 0; i < pts.length; i++) {
      if (has(pts[i][c])) continue;
      let j = i;
      while (j < pts.length && !has(pts[j][c])) j++;
      if (i > 0 && j < pts.length) {
        let down = false, silence = 0, maxSilence = 0;
        for (let k = i; k < j; k++) {
          if (lossCol > 0 && has(pts[k][lossCol]) && pts[k][lossCol] >= 1) down = true;
        }
        const tA = pts[i - 1][0], tB = pts[j][0];
        if (has(tA) && has(tB) && tB > tA) {
          if ((tB - tA) / sStep > 1440) maxSilence = 3;
          else {
            for (let ts = tA + sStep; ts < tB; ts += sStep) {
              const st = stAt(ts);
              if (st === "off") down = true;
              if (st === "ok" || st === "degraded" || st === "standby") silence = 0;
              else if (++silence > maxSilence) maxSilence = silence;
            }
          }
        }
        if (!down && maxSilence <= 2) for (let k = i; k < j; k++) drop[k] = true;
      }
      i = j;
    }
    return pts.filter((_p, k) => !drop[k]);
  }
  // shown() — один раз, когда графики впервые нарисованы (или пришла ошибка): окно, открытое на «Графиках», листается
  // к ним ещё раз — до этого под блоком мало места, и он не доходит до верха
  function chartsBlock(id, shown) {
    const st = { range: "1d", seq: 0, last: null };
    const box = el("div", { class: "kk-eg-charts" });
    const seg = el("div");
    const paint = (j) => {
      st.last = j;
      if (!j || !j.charts) { box.replaceChildren(el("div", { class: "kc__empty", text: t("ep.noCharts") })); return; }
      const cols = j.cols || [], pts = (j.points || []).map((p) => p.slice());     // перерисовка — с тех же точек
      const col = (name) => cols.indexOf(name) + 1;
      // трафик — rx + tx за шаг (байты, metrics.history): свой столбец в конце точки
      const rx = col("rx"), tx = col("tx");
      if (rx > 0 && tx > 0) pts.forEach((p) => { p.push(p[rx] === null && p[tx] === null ? null : (p[rx] || 0) + (p[tx] || 0)); });
      const trafficCol = rx > 0 && tx > 0 ? cols.length + 1 : 0;
      const fmtT = (ts) => (st.range === "1d" ? hhmm(ts) : K.fmtDay ? K.fmtDay(new Date(ts * 1000)) : timeOf(ts));
      const C = window.KaskadCharts;
      // сетка (Claude Design «Сетка на графиках r1»): поле 150, на телефоне 120 (не больше 2 делений); одна колонка чисел
      // на всю шторку — по самому длинному числу всех рядов; единица — в строке названия, объём — одной единицей на ось
      // и за шаг ряда; отметки: сутки — каждые 4 ч (телефон 6), 7 дней — полночь, 90 дней — 1-е число месяца (Claude
      // Design r1b №2: понедельников за 90 дней 13 — подписи прятались бы через одну)
      // ширина места — в полосу «Состояние»; ряды на сетке меряют поле сами (ResizeObserver), onWidth перерисует всё
      const width = box.clientWidth || 0;
      const sm = !!K.isPhone(), sep = K.lang === "en" ? "." : ",";
      const units = t("fmt.bytes").split(" "), step = Number(j.step) || 0;
      const per = step === 300 ? "grid.per5m" : step === 3600 ? "grid.perH" : step === 86400 ? "grid.perD" : "grid.perS";
      const stepT = step >= 3600 ? step / 3600 + " " + t("fmt.h") : Math.max(1, Math.round(step / 60)) + " " + t("fmt.m");
      const rttPts = rttPointsOf(pts, col("rtt_med"), col("loss"), step, j.states);
      // ряд: столбец истории, название, единица (null — объём за шаг ряда), подсказка, вид, правило оси
      const mk = (name, title, unit, fmt, kind, o) => {
        const c = name === "traffic" ? trafficCol : col(name);
        if (!(c > 0)) return null;
        const p = name === "rtt_med" ? rttPts : pts;
        const axis = C.axis(p, c, Object.assign({ K: sm ? 2 : 3, sep }, o || {}));
        return { title, unit: unit === null ? t(per, { u: units[axis.k + 1] || "", d: stepT }) : unit, fmt, kind, c, axis, p };
      };
      const rows = [mk("rtt_med", t("ep.chRtt"), t("grid.ms"), (v) => t("ep.ms", { n: K.fmtInt(v) })), mk("loss", t("ep.chLoss"), "%", (v) => K.fmtInt(v) + "%"),
        mk("mbps", t("ep.chSpeed"), t("grid.mbps"), (v) => t("ep.mbps", { n: K.fmtInt(v) }), "dots"), mk("traffic", t("ep.chTraffic"), null, (v) => K.fmtBytes(v), null, { bytes: true }),
        mk("devices", t("ep.chDevices"), "", (v) => K.fmtInt(v), null, { min: 1 })].filter(Boolean);
      const yw = C.yw([].concat(...rows.map((r) => (C.scale(r.p, r.c).n ? r.axis.ys : []))));
      box.style.setProperty("--grid-yw", yw + "px");                    // и отступ легенды полосы «Состояние»
      // 90 дней — вид отметок по длине данных, а не по вкладке: ось идёт от первой точки ряда, и у выхода моложе ~2 мес.
      // 1-х чисел на ней 0–1 (REV-33714 Б-1); ось берёт первый вид с ≥ 2 отметками: 1-е число → понедельник → полночь
      const time = { kind: st.range === "1d" ? "h" : st.range === "7d" ? "d" : ["m", "w", "d"], hours: sm ? 6 : 4, lang: K.lang, narrow: sm };
      const ts0 = pts.length ? pts[0][0] : 0, ts1 = pts.length ? pts[pts.length - 1][0] : 1;
      box.replaceChildren(...[C.band({ title: t("ep.chStates"), states: j.states || [], ts0, ts1, width, yw, label: (s) => tk("ep.st.", s) }),
        ...rows.map((r) => C.chart({ title: r.title, unit: r.unit, points: r.p, col: r.c, fmt: r.fmt, fmtTs: fmtT, kind: r.kind, axis: r.axis, yw, sm, time, end: t("grid.now"), emptyText: t("ep.noData") }))]);
    };
    const mark = () => { const m = K.liveMark ? K.liveMark("metrics") : null; return m && Number.isFinite(Number(m.ts)) ? Number(m.ts) : null; };
    const draw = (quiet) => {
      seg.replaceChildren(U.seg(RANGES.map(([v, k]) => ({ label: t(k), on: st.range === v, pick: () => { st.range = v; draw(); } })), { aria: t("ep.range") }));
      if (!quiet) { box.replaceChildren(U.skel(2)); st.last = null; }
      const seq = ++st.seq;                                   // ответ прежнего диапазона не рисует поверх нового
      st.at = mark();
      const once = () => { const f = shown; shown = null; if (f) f(); };
      K.API.exits.history(id, st.range).then((j) => { if (seq === st.seq) { paint(j); once(); } },
        (e) => { if (seq === st.seq && !quiet) { box.replaceChildren(U.al("danger", (e && e.message) || t("kit.failed"), "")); once(); } });
    };
    onWidth(box, () => { if (st.last) paint(st.last); });
    // автообновление (3.3.7.10, владелец 24.10: «графики молчат»): сборщик записал минуту истории (live.json → metrics.ts)
    // — «Сутки» перечитываются тихо, без «скелета»; «7 дней» и «90 дней» копятся прореживанием раз в час — не чаще раза
    // в 10 мин. Вкладка скрыта — поток закрыт, событий нет; деталь закрыли — подписка снимается
    const off = K.liveSub ? K.liveSub(() => {
      if (!box.isConnected) { if (st.seen) off(); return; }
      st.seen = true;
      const m = mark();
      if (m === null || st.at === null || !st.last || document.hidden) { if (st.at === null) st.at = m; return; }
      if (m - st.at >= (st.range === "1d" ? 60 : 600)) draw(true);
    }) : null;
    draw();
    return el("div", { class: "kk-eg-blk" }, sub(t("ep.charts"), ""), seg, box);
  }
  function transitionsBlock(id) {
    const list = el("ul", { class: "kk-eg-trans" });
    const more = el("div", { hidden: true });          // «Ещё переходы» — только когда есть следующая страница (UI-1 F14)
    const page = (before) => K.API.exits.transitions(id, { days: 90, limit: 20, before }).then((j) => {
      if (!j.db) { list.replaceChildren(el("li", { class: "kk-eg-empty", text: t("ep.noCharts") })); return; }
      if (!before && !j.items.length) list.replaceChildren(el("li", { class: "kk-eg-empty", text: t("ep.noTrans") }));
      j.items.forEach((x) => list.append(el("li", null, el("span", { class: "gx-mono kk-eg-trans__t", text: timeOf(x.ts) }),
        el("span", null, el("span", { class: "kk-eg-trans__s", text: tk("ep.st.", x.from) + " → " + tk("ep.st.", x.to) }), el("span", { class: "gx-desc", text: x.why ? whyText("ep.whyT.", x.why, x.args, rowOf(id) ? rowOf(id).group : null) : "" })))));
      more.replaceChildren(...(j.next ? [U.btn(t("ep.moreTrans"), "ghost", () => page(j.next))] : []));
      more.hidden = !j.next;
    }, (e) => list.replaceChildren(el("li", { class: "kk-eg-empty", text: (e && e.message) || t("kit.failed") })));
    page(null);
    return el("div", { class: "kk-eg-blk" }, sub(t("ep.trans"), ""), list, more);
  }
  // ── квота и «Не проверять скорость» выхода — своя форма со своей полосой (SE §7.3; PUT /api/gw/exits/<id> с rev, ?dry=1) ──
  // base/draft: {quota: {period, limit_gb, reset_day, warn_pct, action} | null, speed_skip}; правки копятся до «Сохранить».
  // Форма — вне перерисовки детали по данным (отклик меняется каждые секунды — фокус в поле не теряется); свежие данные:
  // правок нет — берёт их, правки есть и объект менялся — список «Применить снова» (Kit.rebaseModel), как у групп.
  const XKEYS = ["quota.period", "quota.limit_gb", "quota.reset_day", "quota.warn_pct", "quota.action", "speed_skip", "mute_notify"];
  const QUOTA_NEW = { period: "month", limit_gb: 100, reset_day: 1, warn_pct: 80, action: "push" };
  let exForm = null;                                     // {id, base, draft, rev, sb, list, listText, v}
  const quotaOf = (r) => (r && r.quota ? { period: r.quota.period, limit_gb: r.quota.limitGb, reset_day: r.quota.resetDay || 1, warn_pct: r.quota.warnPct || 80, action: r.quota.action } : null);
  const exModel = (r) => ({ quota: quotaOf(r), speed_skip: !!(r && r.speedSkip), mute_notify: exitMuteOf(r && r.id) });
  const exCount = (f) => (!same(!!f.base.quota, !!f.draft.quota) ? 1 : 0) + Kit.dirtyKeys(f.base, f.draft, XKEYS).length;
  const exDirty = () => !!exForm && (exCount(exForm) > 0 || exForm.list.length > 0);
  // причина неактивности кнопок «сразу» над выходом id: несохранённая квота или «не проверять скорость» этого выхода
  const exUnsaved = (id) => (exForm && exForm.id === id && exDirty() ? t("kit.unsavedFirst") : "");
  function exValid(f) {
    const q = f.draft.quota;
    if (!q) return true;
    const lim = q.limit_gb;
    return typeof lim === "number" && lim > 0 && Math.abs(Math.round(lim * 10) - lim * 10) < 1e-6 && Number.isInteger(q.reset_day) && q.reset_day >= 1 && q.reset_day <= 28 &&
      Number.isInteger(q.warn_pct) && q.warn_pct >= 50 && q.warn_pct <= 99;
  }
  // тело записи: только изменённое (квота — целиком: пять настроек, §7.9), rev — base_rev формы
  function exBody(f) {
    const b = {};
    if (!same(f.base.quota, f.draft.quota)) b.quota = f.draft.quota ? copy(f.draft.quota) : null;
    if (f.base.speed_skip !== f.draft.speed_skip) b.speed_skip = f.draft.speed_skip;
    if (f.base.mute_notify !== f.draft.mute_notify) b.mute_notify = f.draft.mute_notify;
    b.rev = f.rev;
    return b;
  }
  // conflict — из onConflict: запись уже отвергнута (409), полоса ещё «сохраняет»; без него перекладка ждала следующей
  // перерисовки наперегонки с прогоном «пересчитал» (как defSync маршрута по умолчанию, мелочи после 3.3.7.12 п. 5)
  function exSync(id, conflict) {
    const r = rowOf(id), f = exForm;
    if (!f || f.id !== id || !r) return;
    const fresh = exModel(r), rev = readExRev();
    if (same(fresh, f.base) && f.rev === rev) return;
    if (!conflict && f.sb && f.sb.saving()) return;
    if (!exDirty()) { f.base = copy(fresh); f.draft = copy(fresh); f.rev = rev; f.v++; return; }
    const res = Kit.rebaseModel(f.base, f.draft, fresh, XKEYS.concat(["quota"]));
    f.base = copy(fresh); f.rev = rev; f.draft = res.draft; f.v++;
    if (res.mode === "list") { f.list = res.edits; f.listText = t("ep.exChanged", { name: r.name }); }
  }
  const readExRev = () => (K.R.exits && K.R.exits.data ? K.R.exits.data.rev : null);
  function settingsBlock(id) {
    const r0 = rowOf(id);
    exForm = { id, base: exModel(r0), draft: exModel(r0), rev: readExRev(), sb: null, list: [], listText: "", v: 0 };
    const f = exForm;
    let box = null;
    const renderX = () => { if (box) K.blkForce(box); };
    f.sb = Kit.saveBar({ count: () => exCount(f), valid: () => exValid(f),
      onDry: () => K.API.exits.set(id, exBody(f), true),
      impact: impact([]),
      onSave: () => K.API.exits.set(id, exBody(f)),
      onCancel: () => { f.draft = copy(f.base); f.list = []; f.v++; renderX(); refreshButtons(); },
      onSaved: (res, how) => { if (how === "ok") { f.base = copy(f.draft); f.list = []; K.toast(t("ep.xSaved"), "", "success"); } refreshButtons(); K.loadAll(["exits", "policy"]).then(() => { f.v++; renderX(); }); },
      onConflict: () => K.loadAll(["exits", "policy"]).then(() => { const r = rowOf(id); if (!r) return { mode: "gone" }; const before = f.list.length; exSync(id, true); renderX(); return { mode: f.list.length > before || f.list.length ? "list" : "silent", listText: f.listText }; }),
      list: () => f.list.map((ed) => ({ text: t("ep.editLine", { what: t(ed.key === "speed_skip" ? "ep.speedSkip" : ed.key === "mute_notify" ? "ep.muteNotify" : "ep.qOn") }), apply: () => { f.draft = Kit.applyAgain(f.draft, ed); f.list = f.list.filter((x) => x !== ed); f.v++; renderX(); } })) });
    box = K.blk(() => { exSync(id); const r = rowOf(id); const g = r ? groupOf(r.group) : null;
      return { v: f.v, base: JSON.stringify(f.base), list: f.list.length, sp: !!(g && g.checks && g.checks.speed && g.checks.speed.enabled), mute: exitMuteOf(id), gone: !r }; }, (v) => {
      if (v.gone) return null;
      const d = f.draft;
      const rebuild = () => { f.v++; f.sb.update(); refreshButtons(); renderX(); };
      const kids = [sub(t("ep.xTitle"), t("ep.xText"))];
      kids.push(swLive(t("ep.qOn"), t("ep.qOnD"), () => !!d.quota, (on) => { d.quota = on ? copy(f.base.quota || QUOTA_NEW) : null; rebuild(); }));
      if (d.quota) {
        const q = d.quota;
        const num = (key, min, max, label, step) => {
          const i = U.input({ value: q[key], aria: label, type: "number", num: true, im: step ? "decimal" : "numeric" });
          i.classList.add("kk-eg-num"); i.min = String(min); i.max = String(max);
          i.addEventListener("input", () => { const n = Number(i.value); q[key] = i.value === "" || !isFinite(n) ? null : n; i.setAttribute("aria-invalid", String(!exValid(f))); f.sb.update(); refreshButtons(); });
          return el("label", { class: "kk-eg-qf" }, el("span", { class: "kk-eg-l", text: label }), i);
        };
        const sel = (key, items, label) => el("label", { class: "kk-eg-qf" }, el("span", { class: "kk-eg-l", text: label }),
          U.select(items, q[key], (x) => { q[key] = x; if (key === "period") rebuild(); else { f.sb.update(); refreshButtons(); } }, { aria: label }));
        kids.push(el("div", { class: "kk-eg-qform" },
          sel("period", [{ v: "month", l: t("ep.qMonth") }, { v: "day", l: t("ep.qDay") }], t("ep.qPeriod")),
          num("limit_gb", 0.1, 100000, t("ep.qLimit"), true),
          q.period === "month" ? num("reset_day", 1, 28, t("ep.qReset")) : null,
          num("warn_pct", 50, 99, t("ep.qWarn")),
          sel("action", [{ v: "remove", l: t("ep.then.remove") }, { v: "standby", l: t("ep.then.standby") }, { v: "push", l: t("ep.then.push") }], t("ep.qAction"))));
        kids.push(el("div", { class: "gx-hint", text: t("ep.qErr") }), el("div", { class: "gx-hint", text: t("ep.quotaHonest") }));
      }
      // q27: отключить пуш-уведомления по этому выходу (mute_notify)
      kids.push(swLive(t("ep.muteNotify"), t("ep.muteNotifyD"), () => !!d.mute_notify, (on) => { d.mute_notify = on; f.sb.update(); refreshButtons(); }));
      // «Не проверять скорость этого выхода» — когда тест скорости включён у группы (§5.3)
      if (v.sp || f.base.speed_skip) kids.push(swLive(t("ep.speedSkip"), t("ep.speedSkipD"), () => d.speed_skip, (on) => { d.speed_skip = on; f.sb.update(); refreshButtons(); }));
      kids.push(f.sb.el);
      if (f.list.length) f.sb.setList(f.listText); else f.sb.refresh();
      return el("div", { class: "kk-eg-blk", "data-eg-xform": id }, ...kids);
    }, { tag: "div" });
    return box;
  }
  let sheet = null;
  // at — "charts": нажатие на линию выхода в списке — окно сразу на «Графиках», период «Сутки» (HANDOFF «Выходы (В1, В2)»)
  function openExit(id, at) {
    if (sheet) sheet.close();
    // несохранённые квота/«не проверять скорость» — вопрос при закрытии листа (SE §7, правка 7)
    const s = K.openSheet({ title: exitName(id), wide: true, guard: exDirty, save: () => (exForm && exForm.sb ? exForm.sb.save() : Promise.resolve(true)),
      onDiscard: () => { exForm = null; refreshButtons(); },
      onClose: () => { if (sheet === s) sheet = null; dropDetailActs(true); actionsLive.clear(); exForm = null; refreshButtons(); } });
    sheet = s;
    const body = K.blk(() => {
      const r = rowOf(id);
      return { r: r ? [r.name, r.proto, r.udp, r.udpStatus, r.pstate, r.enabled, r.group, r.tier, r.rttMs, r.tcpMs, r.httpMs, r.lossPct, r.devices, r.country, r.quota, r.recovering, r.unstable, r.filtered, r.manualWhy, r.speed, r.reasons, r.addr, r.ip, exitMuteOf(id)] : null, rev: readRev() };
    }, (v) => {
      const r = rowOf(id);
      if (!r) { s.setHead([el("div", { class: "kk-eg-dhead" }, el("h2", { class: "gx-h2", text: exitName(id) })), s.closeBtn()]); return [K.R.exits.loaded ? U.al("warning", t("kit.goneElse"), "") : U.skel(3)]; }
      // шапка — имя выхода с правкой на месте (RN §4.1: PUT /api/gw/exits/<id> {name}, без rev) и вид ключа
      const name = Kit.rename({ value: r.name, aria: t("ep.exitName"), empty: true, reset: { label: t("rn.resetExit") },
        save: (x, dup) => K.API.exits.set(id, dup ? { name: x, allow_duplicate: true } : { name: x }).then((res) => { K.loadAll(["exits", "people"]); return { label: (res && res.shown) || x, note: res && res.note }; }) });
      s.setHead([el("div", { class: "kk-eg-dhead" }, el("h2", { class: "gx-h2 kk-eg-name" }, name.el), el("span", { class: "gx-desc", text: kindText(r) })), s.closeBtn()]);
      return detail(r);
    }, { hold: true });
    // на «Графики» — сразу и ещё раз, когда они нарисованы, если человек сам ещё не листал окно
    const go = at === "charts" ? { on: true } : null;
    const toCharts = () => { if (go && go.on && charts.isConnected) charts.scrollIntoView({ block: "start" }); };
    const charts = chartsBlock(id, go ? toCharts : null);
    s.body.append(body, settingsBlock(id), charts, transitionsBlock(id));
    if (go) {
      ["wheel", "touchstart", "keydown"].forEach((ev) => s.body.addEventListener(ev, () => { go.on = false; }, { once: true, passive: true }));
      requestAnimationFrame(toCharts);
    }
  }
  // подтверждения детали: деталь пересобирается по данным (отклик — каждые секунды) — прежние уходят, а не копятся.
  // Раскрытое подтверждение держит свой ряд «eg-detail:<id>» (blkHold ядра): блок собирается заново, а на место нового
  // ряда встаёт прежний (holdRows) — его действия не уничтожаем, иначе ряд вернётся пустым и подтверждение пропадёт
  // (409 на «Всё равно» → reread → новая rev → пересборка, REV-s1-t8m-3 З-2). Их снимет следующая сборка, когда ряд
  // отпустят или он ушёл со страницы, и закрытие листа (all)
  let detailActs = [];
  function dropDetailActs(all) {
    const held = (ca) => { if (all || !ca.el.isConnected) return false; const row = ca.el.closest('[data-hold-row^="eg-detail:"]'); return !!row && !!row.querySelector(".kk-ca.is-confirm"); };
    const keep = detailActs.filter(held);
    detailActs.forEach((ca) => { if (keep.indexOf(ca) < 0) { actionsLive.delete(ca); ca.destroy(); } });
    detailActs = keep;
  }
  const trackD = (ca) => { detailActs.push(ca); return track(ca); };
  // «Перенести в группу…» детали — кнопка «сразу»: неактивна при правках группы выхода и его квоты (refreshButtons)
  function moveBtn(id, dis) {
    const b = U.btn(t("ep.moveTo"), "tertiary", () => { if (!dis()) moveDialog(id); }, { icon: "split" });
    b.dataset.egMove = id;
    const w = dis(); b.disabled = !!w; b.title = w;
    return b;
  }
  function detail(r) {
    dropDetailActs();
    const id = r.id, g = r.group;
    const why = reasonText(r);
    const gi = groupOf(g), ti = gi ? gi.tiers.findIndex((x) => x.id === r.tier) : -1;
    const kv = (k, v) => el("div", { class: "kk-eg-kv" }, el("span", { class: "gx-desc", text: k }), el("span", { text: v }));
    // внутренний выход (T15 Q6, кадры 3.1, 3.3): роутер (K.domMark), шаг вместо уровня и что сейчас с российскими сайтами
    const isRu = r.role === "ru" || !!(gi && gi.role === "ru");
    const kids = [el("div", { class: "kk-eg-dstate" }, K.countryBadge?.(id), stateChip(r), ipBadge(r), isRu ? K.domMark(12, "gx-chip gx-chip--tag") : null, ...marks(r), why ? el("span", { class: "gx-desc", text: why }) : null),
      kv(t("ep.group"), g ? groupLabel(g) + (ti >= 0 ? " · " + (isRu ? t("ep.ru.stepN", { n: ti + 1 }) : tierLabel(gi.tiers[ti], ti)) : "") : "—"),
      kv(t("ep.devices"), r.devices !== null ? K.fmtInt(r.devices) : "—"),
      isRu && gi ? kv(t("ep.ru.fNow"), ruNowText(gi, ruNow(gi))) : null,
      r.proto === "http" ? kv("UDP", t("ep.proxyHttp")) : r.proto === "socks5" ? kv("UDP",
        t(!r.udp ? "ep.proxyOff" : r.udpStatus === "ok" ? "ep.proxyOk" : r.udpStatus === "failed" ? "ep.proxyFailed" : "ep.proxyUnknown")) : null,
      kv(t("ex.xt.latency"), K.exLatency(r)),
      kv(t("ep.loss"), r.lossPct !== null ? K.fmtInt(r.lossPct) + "%" : "—"),
      kv(t("ep.country"), r.country ? r.country.code : "—")];
    const rev = readRev;
    const dis = () => unsavedWhy(g) || exUnsaved(id);
    const done = (okKey) => (res, how) => { Promise.resolve(reread()).then(() => { if (how === "ok" && okKey) K.toast(t(okKey, { name: r.name }), "", "success"); if (how === "gone") K.toast(t("kit.goneElse"), "", "info"); }); };
    if (r.country && r.country.was) {
      const acc = trackD(Kit.confirmAction({ label: t("ep.countryAccept"), anywayLabel: t("ep.countryAcceptLow"), dis, readRev: rev, reread, dry: () => K.API.exits.country(id, { accept: true }, true),
        run: (x) => K.API.exits.country(id, { accept: true, rev: x }), impact: impact([]), onDone: done("ep.countryDone") }));
      // российский: без условия «Страна не та» выход из-за страны не снимается — сказать и предложить условие
      const keep = isRu && gi && !(gi.rules || []).some((x) => x.when && (x.when.conds || []).some((c) => c.metric === "country"));
      kids.push(el("div", { class: "gx-al gx-al--warning kk-eg-country", role: "status" }, el("span", { text: t("ep.countryChanged", { was: r.country.was, now: r.country.code }) + (keep ? " " + t("ep.ru.countryKeep") : "") }), acc.el,
        keep ? U.btn(t("ep.ru.addCountryCond"), "tertiary", () => toGroups(gi.id)) : null));
    }
    if (r.speed) kids.push(kv(t("ep.speedLast"), t("ep.speedVal", { d: K.fmtInt(r.speed.mbps), u: r.speed.up !== null ? K.fmtInt(r.speed.up) : "—", at: timeOf(r.speed.ts) })));
    const q = quotaBlock(r);
    if (q) kids.push(q);
    // кнопки над выходом: сразу, своим запросом, подтверждение на месте со своим ?dry=1 (SE §7.3)
    // «Вернуть»: в запасе, ждёт проверки ключа подписки или квота исчерпана (проверки остановлены до сброса, §5.6)
    const standby = r.pstate === "standby" || r.manualWhy || r.manual === "maintenance" || (r.quota && r.quota.pausedUntil) || r.reasons.some((x) => x.code === "quota");
    const editB = U.btn(t("ep.editExit"), "tertiary", () => { if (!dis()) editExitDialog(id); }, { icon: "pencil" });
    editB.dataset.egMove = id;
    const editWhy = dis(); editB.disabled = !!editWhy; if (editWhy) editB.title = editWhy;
    const tierB = gi && (gi.tiers.length > 1 || gi.tiers.length < MAX_TIERS) ? U.btn(t("ep.tierMove"), "tertiary", () => { if (!dis()) tierDialog(gi.id, id); }, { icon: "layers" }) : null;
    if (tierB) { tierB.dataset.egMove = id; tierB.disabled = !!editWhy; if (editWhy) tierB.title = editWhy; }
    const acts = [
      U.btn(t("ep.speedNow"), "tertiary", () => K.API.exits.speedtest(id).then(() => K.toast(t("ep.speedStarted"), "", "info"), (e) => K.toast(t("kit.failed"), (e && e.message) || "", "danger")), { icon: "chart-column" }),
      editB, tierB,
      trackD(Kit.confirmAction({ label: t(standby ? "ep.restore" : "ep.standby"), anywayLabel: t(standby ? "ep.restoreLow" : "ep.standbyLow"), dis, readRev: rev, reread,
        question: t(standby ? "ep.restoreQ" : "ep.standbyQ", { name: r.name }),
        dry: () => K.API.exits.manual(id, { state: standby ? "restore" : "standby" }, true), run: (x) => K.API.exits.manual(id, { state: standby ? "restore" : "standby", rev: x }),
        impact: impact([]), onDone: done(standby ? "ep.restored" : "ep.standbyDone") })).el,
      trackD(Kit.confirmAction({ label: t("ep.maint"), anywayLabel: t("ep.maintLow"), dis, readRev: rev, reread, question: t("ep.maintQ", { name: r.name }),
        dry: () => K.API.exits.manual(id, { state: "maintenance" }, true), run: (x) => K.API.exits.manual(id, { state: "maintenance", rev: x }), impact: impact([]), onDone: done("ep.maintDone") })).el,
      moveBtn(id, dis),
      trackD(Kit.confirmAction({ label: t(r.enabled ? "ep.disable" : "ep.enable"), anywayLabel: t(r.enabled ? "ep.disableLow" : "ep.enableLow"), dis, readRev: rev, reread,
        question: t(r.enabled ? "ep.disableQ" : "ep.enableQ", { name: r.name }),
        dry: () => K.API.exits.enabled(id, { on: !r.enabled }, true), run: (x) => K.API.exits.enabled(id, { on: !r.enabled, rev: x }), impact: impact([]), onDone: done(r.enabled ? "ep.disabled" : "ep.enabled") })).el,
      trackD(Kit.confirmAction({ label: t("ep.delKey"), anywayLabel: t("ep.delKeyLow"), kind: "dsoft", del: true, dis, readRev: rev, reread, question: t("ep.delKeyQ", { name: r.name }),
        dry: () => K.API.exits.del(id, null, true), run: (x) => K.API.exits.del(id, x), impact: impact([]),
        // как «Удалить ключ» плитки (T-3318-recheck-fix2 №3): обрыв на записи — ключа нет в свежем списке: удалён
        applied: () => K.load("exits").then(() => !rowOf(id)),
        onDone: (res, how) => { const fresh = Promise.resolve(reread()); if (how === "ok" || how === "gone" || how === "applied") { if (sheet) sheet.close(); fresh.then(() => K.toast(how === "gone" ? t("kit.gone") : t("ep.keyDeleted", { name: r.name }), how === "applied" ? t("kit.appliedCut") : how === "ok" && res && typeof res.text === "string" ? res.text : "", how === "gone" ? "info" : "success")); } } })).el,
    ].filter(Boolean);
    kids.push(el("div", { class: "kk-eg-dacts", "data-hold-row": "eg-detail:" + id }, ...acts));
    return kids;
  }

  // ── часть «Выходы › Российские группы» (T15 Q6, SPEC-groups §8.1; РФ-группы Ш1 29.10) ─────────────────────────────
  // Группа — та же карточка, что в «Группах» (groupCard: владелец 28.10 «как у выходов» — уровни, способ выбора, условия,
  // «Поведение и проверки», «Сохранить»), свёрнута строкой: «РФ», имя, «1 уровень · 2 ключа · 2 устройства · выбрали: …»,
  // «сейчас: …»; в теле, после уровней, — её факты (кто выбрал и «Список», проверки и их трафик, DNS через «Основную»,
  // страна и «Добавить условие»). Над карточками — «+ Группа · + Ключ» и схема; под ними — российские ключи вне групп.
  // Шаг группы — из live.groups сборщика (SSE), без него — по состоянию её ключей. Групп нет — «Российских групп пока
  // нет» (узел после обновления: российские сайты у всех идут напрямую, как раньше).
  const ruGroups = () => { const p = pol(); return p ? p.policy.groups.filter((g) => g.role === "ru") : []; };
  const usable = (r) => !!r && r.enabled !== false && (r.pstate === "ok" || r.pstate === "degraded");
  const exitsOfGroup = (g) => [].concat(...g.tiers.map((tr) => tr.exits));
  // шаг группы: {exit — через какой ключ идут, tier/ti/n — уровень, где годных ключей два и больше (устройства разложены
  // между ними способом выбора: REV-plan З-5 — не «через первый»), last — "direct" | "block" (последний шаг), since,
  // wait — сервер не достаёт до российских адресов}. live.groups — решение сборщика; без него — первый уровень с годным
  function ruNow(g) {
    const lg = K.liveMark("groups"), lv = lg && lg[g.id] && typeof lg[g.id] === "object" ? lg[g.id] : null;
    const pl = K.liveMark("policy"), wait = !!(pl && pl.node_ru_offline);
    const ids = exitsOfGroup(g);
    if (!ids.length) return { exit: null, last: g.fail === "block" ? "block" : "direct", since: null, empty: true, wait };
    const good = (tr) => tr.exits.filter((id) => usable(rowOf(id)));
    // сборщик назвал рабочий уровень — он (годные ключи уровня, иначе первый: выбирает способ уровня)
    let tr0 = lv && lv.active_tier ? g.tiers.find((tr) => tr.id === lv.active_tier && tr.exits.length) || null : null;
    if (!tr0 && !(lv && lv.last_step)) tr0 = g.tiers.find((tr) => good(tr).length) || null;
    if (tr0) {
      // кому достаются новые устройства — по рядам сборщика (PLAN-order Ш5: тот же расчёт, что выбор): очередь — первый
      // ряд, доли — все ряды; без рядов — рабочие ключи уровня. Один — его имя; несколько — «уровень · N ключей»
      const rk = lv && lv.ranks ? lv.ranks[tr0.id] : null;
      const rr = rk && Array.isArray(rk.rows) && rk.rows.length ? (rk.queue ? [rk.rows[0]] : rk.rows) : null;
      const ok = rr ? [].concat(...rr.map((row) => row.map((x) => x.id))).filter((id) => tr0.exits.indexOf(id) >= 0) : good(tr0);
      const n = ok.length || tr0.exits.length;
      if (n >= 2) return { exit: null, tier: tr0, ti: g.tiers.indexOf(tr0), n, last: null, since: null, wait };
      return { exit: ok[0] || tr0.exits[0], last: null, since: null, wait };
    }
    let since = lv && lv.since ? lv.since : 0;
    if (!since) ids.forEach((id) => { const r = rowOf(id); if (r && typeof r.since === "number" && r.since > since) since = r.since; });
    return { exit: null, last: lv && lv.last_step ? lv.last_step : (g.fail === "block" ? "block" : "direct"), since: since || null, wait };
  }
  // метка «сейчас: …» шапки карточки: через выход — зелёная; последний шаг — жёлтая (зарубежные сайты работают, поэтому
  // не красная «нет выхода», D-026); сервер не достаёт до российских адресов — жёлтая «ждём связи»
  function ruNowText(g, now) {
    if (now.wait) return t("ep.ru.nowWait");
    if (now.exit) return t("ep.ru.nowVia", { x: exitName(now.exit) });
    if (now.tier) return t("ep.ru.nowTier", { n: tierLabel(now.tier, now.ti), k: K.tn("ep.ru.keysN", now.n) });
    if (now.empty) return t("ep.ru.nowDirect");
    const at = now.since ? K.fmtTs(now.since) : "";
    return t(now.last === "block" ? (at ? "ep.ru.nowBlockSince" : "ep.ru.nowBlock") : (at ? "ep.ru.nowDirectSince" : "ep.ru.nowDirectDown"), { t: at });
  }
  const ruNowChip = (g, now) => U.chip(ruNowText(g, now), (now.exit || now.tier) && !now.wait ? "success" : now.empty && !now.wait ? "default" : "warning");
  // кто выбрал группу (GET /api/rules: своё ru_via у пользователя и у устройства; «inherit» — не выбор)
  function ruWho(gid) {
    const rd = K.R.rules && K.R.rules.loaded && !K.R.rules.missing && K.R.rules.data ? K.R.rules.data : null;
    if (!rd || !Array.isArray(rd.users)) return { u: 0, d: 0, known: false };
    return { u: rd.users.filter((x) => x && x.ru_via === gid).length, d: (Array.isArray(rd.devices) ? rd.devices : []).filter((x) => x && x.ru_via === gid).length, known: true };
  }
  const ruWhoText = (w) => (!w.known ? "—" : !w.u && !w.d ? t("ep.ru.whoNone") : [w.u ? K.tn("ep.ru.usersN", w.u) : "", w.d ? K.tn("ep.ru.devicesN", w.d) : ""].filter(Boolean).join(", "));
  // к карточке группы: российская — раскрыть в «Российских группах» (решение 10), зарубежная — в «Группах»
  const toGroups = (gid) => { const g = groupOf(gid); if (g && (g.role || "abroad") === "ru") focusGroup(gid); else K.goNav("exits", { tab: "groups", focus: gid }); };
  const ruPick = (gid) => (K.ruPick ? K.ruPick(gid) : K.goNav("rules", { tab: "profile" }));
  const addKey = (gid) => (K.addKey ? K.addKey({ group: gid }) : null);
  // «≈ до 80 МБ в сутки на проверки» и по выходам: «Роутер» (AWG) до 10 МБ (forecast политики и probe_mb_day выходов)
  function ruChecks(g) {
    const p = pol(), fc = p && p.forecast && p.forecast.probe_mb_day ? p.forecast.probe_mb_day[g.id] : null;
    const fr = (g.checks && g.checks.freq) || {};
    const per = exitsOfGroup(g).map((id) => { const r = rowOf(id); return r && r.probeMbDay !== null && r.probeMbDay !== undefined ? t("ep.ru.probeExit", { x: r.name, k: r.kind === "awg" ? "AWG" : kindText(r), n: K.fmtNum1(r.probeMbDay) }) : ""; }).filter(Boolean);
    const how = fr.mode === "lazy" ? t("ep.ru.lazy") : tk("ep.freq.", fr.mode || "normal");
    return { v: fc !== null && fc !== undefined ? t("ep.ru.probeDay", { n: K.fmtInt(fc) }) : t("ep.ru.probeUnknown"), s: [how].concat(per.length ? [per.join(", ")] : []).join(" "),
      word: fr.mode === "lazy" ? t("ep.freq.lazy") : tk("ep.freq.", fr.mode || "normal"), per: per.join(", ") };
  }
  function ruCountry(g) {
    const geo = (g.checks && g.checks.geo) || {};
    if (geo.enabled === false) return { v: t("ep.ru.countryOff"), s: "" };
    const every = geo.every_h === 24 || !geo.every_h ? t("ep.ru.daily") : t("ep.ru.everyH", { n: K.fmtInt(geo.every_h) });
    return { v: t("ep.ru.countryExp", { c: geo.expect || "RU", every }), s: (g.rules || []).some((r) => r.when && (r.when.conds || []).some((c) => c.metric === "country")) ? "" : t("ep.ru.countryHint") };
  }
  // кто выбрал: имена пользователей (для подписи «Мама, Папа»), до трёх и «…»
  function ruWhoNames(gid) {
    const rd = K.R.rules && K.R.rules.loaded && !K.R.rules.missing && K.R.rules.data ? K.R.rules.data : null;
    const us = rd && Array.isArray(rd.users) ? rd.users.filter((x) => x && x.ru_via === gid && typeof x.name === "string").map((x) => x.name) : [];
    return us.length > 3 ? us.slice(0, 3).join(", ") + ", …" : us.join(", ");
  }
  // настройки группы (макет it1 Д3 Р1, kk-rukv) — в общей карточке после уровней: подпись · значение и пояснение ·
  // действие у правого края. «Если все выходы недоступны» — сама форма (failRow) выше, здесь не повторяется
  function ruFacts(gid) {
    const g = forms[gid].draft, w = ruWho(gid), ch = ruChecks(g), co = ruCountry(g), m = groupOf("main");
    const btn = (label, on) => U.btn(label, "ghost", on, { sm: true });
    const dns = m && m.fail === "block" ? t("ep.ru.dnsBlock", { g: groupLabel("main") }) : t("ep.ru.dnsProxy");
    const row = (k, v, s2, act) => el("div", { class: "kk-rukv__r" }, el("span", { class: "kk-rukv__k", text: k }),
      el("span", { class: "kk-rukv__v" }, el("b", { text: v }), s2 ? el("span", { text: s2 }) : null), el("span", { class: "kk-rukv__e" }, act || null));
    return el("div", { class: "kk-eg-blk" }, sub(t("ep.ru.factsT"), ""), el("div", { class: "kk-rukv", role: "group", "aria-label": t("ep.ru.factsL", { g: groupLabel(gid) }), "data-eg-rukv": gid },
      row(t("ep.ru.fWho"), ruWhoText(w), ruWhoNames(gid), btn(t("ep.ru.list"), () => ruPick(gid))),
      row(t("ep.ru.fChecks"), ch.word, [ch.v, ch.per].filter(Boolean).join(" · ")),          // как в макете: частота, под ней объём
      row(t("ep.ru.fDns"), t("ep.ru.dnsV", { g: groupLabel("main") }), dns),
      row(t("ep.ru.fCountry"), co.v, co.s, co.s ? btn(t("ep.ru.addCond"), () => addCountryRule(gid)) : null)));
  }
  // «Добавить условие» у строки «Страна»: условие «Страна не та» в черновик группы и его форма раскрыта (сохраняет
  // «Сохранить» группы, как любое условие); условий уже 20 или проверок ухода 5 — только раскрыть «Условия»
  function addCountryRule(gid) {
    const f = forms[gid];
    if (!f || f.gone) return;
    const g = f.draft;
    open[gid] = true;
    if (g.rules.length < 20 && whenConds(g) < 5) { const r = RULE_TPL.country(g); g.rules.push(r); RULE_OPEN[gid] = r.id; touchPreset(g); }
    edited(gid);
    const at = f.card && f.card.isConnected ? f.card.querySelector(".kk-eg-rulef") || f.card.querySelector(".kk-eg-rules") : null;
    if (at) try { at.scrollIntoView({ block: "center" }); } catch (e) { /* старый браузер */ }
  }
  // схема «Пользователь → Роутер или сервер в России → Российский сайт» и «Зачем» (№31а, макет it1 Д3 Р1 r2):
  // на всю ширину части, первой карточкой — сначала графика, потом цифры
  function ruScheme() {
    const node = (ic, b, s, mid) => el("li", { class: "kk-rus__n" + (mid ? " kk-rus__n--mid" : "") }, el("span", { class: "kk-rus__ic", "aria-hidden": "true" }, K.icon(ic, 20)), el("b", { text: b }), el("span", { text: s }));
    const arr = (s) => el("li", { class: "kk-rus__a", "aria-hidden": "true" }, el("span", { text: s }));
    return el("section", { class: "gx-card kk-rus", "aria-label": t("ep.ruScheme.l") },
      el("ol", { class: "kk-rus__flow" }, node("persons", t("ep.ruScheme.user"), t("ep.ruScheme.userS")), arr(t("ep.ruScheme.a1")),
        node("router", t("ep.ruScheme.router"), t("ep.ruScheme.routerS"), true), arr(t("ep.ruScheme.a2")), node("globe", t("ep.ruScheme.site"), t("ep.ruScheme.siteS"))),
      el("p", { class: "kk-rus__why" }, el("b", { text: t("ep.ruScheme.whyB") }), " " + t("ep.ruScheme.why")));
  }
  // состояние российского выхода словом и значком (kk-xst): годен · ухудшен · в запасе · не работает · проверяется
  const XST = { ok: ["ok", "check"], degraded: ["warn", "triangle-exclamation"], standby: ["off", "pause"], off: ["bad", "xmark"], unknown: ["none", "dot-o"], nodata: ["none", "dot-o"] };
  function ruState(r) {
    const k = r.enabled === false ? "off" : r.pstate || "unknown", x = XST[k] || XST.unknown;
    const word = r.enabled === false ? t("ep.ru.stOff") : tk("ep.st.", k);
    const why = r.enabled === false ? "" : reasonText(r);
    return el("span", { class: "kk-xst kk-xst--" + x[0], title: [word, why, r.since && k !== "ok" ? t("ep.ru.since", { t: K.fmtTs(r.since) }) : ""].filter(Boolean).join(" · ") },
      el("span", { class: "kk-xst__ic", "aria-hidden": "true" }, K.icon(x[1], 14)), el("span", { class: "kk-xst__w", text: word }));
  }
  function ruStepOf(r) {
    const g = groupOf(r.group), i = g ? g.tiers.findIndex((tr) => tr.id === r.tier) : -1;
    return g ? groupLabel(g.id) + (i >= 0 ? " · " + t("ep.ru.stepN", { n: i + 1 }) : "") : "—";
  }
  function ruExitsCard(list, phone) {
    if (!list.length) return null;
    if (phone) {
      return Kit.msec(t("ep.ru.exits"), [Kit.moreLine(t("ep.ru.exitsS"), { title: t("ep.ru.exits") }), Kit.mlist(list.map((r) => Kit.mrow({ lead: { icon: "router" }, title: r.name,
        sub: (r.proto === "socks5" || r.proto === "http" ? kindText(r) + " · " : "") + ruStepOf(r) + " · " + (r.enabled === false ? t("ep.ru.stOff") : tk("ep.st.", r.pstate || "unknown")), key: "exit:" + r.id, aria: r.name, onClick: () => openExit(r.id) })))]);
    }
    const head = el("div", { class: "kk-rux__h", "aria-hidden": "true" }, el("span", { text: t("ep.ru.cExit") }), el("span", { text: t("ep.ru.cStep") }), el("span", { text: t("ep.ru.cState") }),
      el("span", { class: "kk-rux__c4", text: t("ep.ru.cDev") }));   // 5-я колонка (меню строки) без подписи — пустой span дал бы лишний зазор
    const rowsN = list.map((r) => {
      const where = [kindText(r), r.unnamed ? "" : r.host].filter(Boolean).join(" · ");
      const famChip = ipBadge(r);
      const open = el("button", { type: "button", class: "kk-rux__n", "aria-label": t("ep.ru.openExit", { x: r.name }) }, el("span", { class: "kk-rux__ic" }, K.icon("router", 14)),
        el("span", { class: "kk-rux__nb" }, el("span", { class: "kk-rux__nt", text: r.name, title: r.name }),
          el("span", { class: "kk-rux__ns", title: [ipWord(r), where].filter(Boolean).join(" · ") }, famChip, famChip && where ? " " : null, where || null)));
      open.addEventListener("click", () => openExit(r.id));
      const menu = U.menu([{ label: t("ep.ru.details"), icon: "sliders", on: () => openExit(r.id) },
        { label: t("ep.editExit"), icon: "pencil", on: () => editExitDialog(r.id) },
        { label: t("ep.moveTo"), icon: "split", on: () => moveDialog(r.id) },
        r.group ? { label: t("ep.removeFrom"), icon: "xmark", on: () => removeDialog(r.id, r.group) } : null],
        { label: t("ep.ru.moreOf", { x: r.name }), aria: t("ep.ru.moreOf", { x: r.name }), cls: "ga-btn--xs" });
      return el("div", { class: "kk-rux__r", "data-hold-row": "rux:" + r.id, "data-eid": r.id }, open, el("span", { class: "kk-rux__g", text: ruStepOf(r), title: ruStepOf(r) }), ruState(r),
        el("span", { class: "kk-rux__d kk-rux__c4", text: r.devices !== null && r.devices !== undefined ? K.fmtInt(r.devices) : "—" }), menu);
    });
    return el("section", { class: "gx-card kk-rux", "aria-label": t("ep.ru.exits") },
      el("div", { class: "kk-rux__top" }, el("div", { class: "kk-rux__tt" }, el("h2", { class: "gx-card__title", text: t("ep.ru.exits") }), el("span", { class: "kk-rux__s", text: t("ep.ru.exitsS") }))),
      head, ...rowsN);
  }
  function ruEmpty() {
    return el("section", { class: "gx-card kk-empty", "data-find": "exits.rugEmpty" },
      el("div", { class: "gx-card__ic gx-card__ic--muted" }, K.icon("layers", 20)),
      el("h2", { class: "kk-empty__t", text: t("ep.ru.emptyT") }),
      el("p", { class: "kk-empty__p", text: t("ep.ru.emptyText") }),
      el("div", { class: "kk-empty__b" }, U.btn(t("ep.ru.addRuKey"), "primary", () => addKey("+ru"), { md: true, icon: "plus" }),
        U.btn(t("ep.addGroup"), "tertiary", () => addGroupDialog("ru"), { md: true, icon: "plus" })));
  }
  let ruBox = null, ruCardsBox = null;
  function renderRu() { if (ruBox && ruBox.isConnected) K.blkForce(ruBox); }
  // карточки российских групп в своей коробке (как cardsBox «Групп»): renderAll после записи и перекладки форм
  // перерисовывает и их
  function renderRuCards() {
    const p = pol();
    if (!p || !ruCardsBox) return;
    ruCardsBox.replaceChildren(...cardsOf(p, true));
    ruCardsBox.querySelectorAll(".ko-blk").forEach(koFit);
  }
  function buildRu(root, o) {
    const phone = !!(o && o.phone);
    ruCardsBox = el("div", { class: "kk-eg-cards" });
    const top = K.blk(() => {
      const gs = ruGroups(), lg = K.liveMark("groups"), pl = K.liveMark("policy");
      const ids = gs.map((g) => g.id);
      return { st: K.R.policy.loaded ? (K.R.policy.missing ? "missing" : "ready") : K.R.policy.error ? "error" : "loading",
        rev: pol() ? pol().rev : null, g: JSON.stringify(gs),
        ex: rows().filter((r) => r.role === "ru" || ids.indexOf(r.group) >= 0).map((r) => [r.id, r.name, r.proto, r.udp, r.udpStatus, r.pstate, r.group, r.tier, r.devices, r.enabled, r.since, r.probeMbDay, r.rttMs]),
        lv: lg ? ids.map((id) => lg[id] || null) : null, wait: !!(pl && pl.node_ru_offline), gone: Object.keys(forms).filter((k) => forms[k].gone && isRuForm(k)).join(","),
        who: ids.map((id) => { const w = ruWho(id); return [w.u, w.d, w.known, ruWhoNames(id)]; }), main: [(groupOf("main") || {}).fail, groupLabel("main")], fc: pol() ? JSON.stringify(pol().forecast || {}) : "" };
    }, (v) => {
      if (v.st === "loading") return K.Tpl ? K.Tpl.state("loading", { rows: 3, card: true }) : U.skel(3);
      if (v.st === "error") return K.Tpl ? K.Tpl.state("error", { text: K.R.policy.error ? K.R.policy.error.message : "", onRetry: () => K.loadAll(["policy"]) }) : U.skel(1);
      if (v.st === "missing") return K.Tpl ? K.Tpl.state("empty", { icon: "pool", title: t("ep.missingT"), text: t("ep.missing") }) : U.skel(1);
      const gs = ruGroups(), ids = gs.map((g) => g.id);
      const list = rows().filter((r) => r.role === "ru" || ids.indexOf(r.group) >= 0);
      // №31 (макет it1 Д3 Р1 r2): «+ Группа · + Ключ» строкой над схемой у правого края, схема и карточки групп — на всю
      // ширину части. Российские ключи вне групп (редкость: группа удалена по-старому) — отдельной карточкой ниже,
      // чтобы не пропали из вида
      const out = [];
      if (gs.length) {
        const addG = U.btn(t("ep.addGroup"), "tertiary", () => addGroupDialog("ru"), { md: true, icon: "plus" });
        const addK = U.btn(t("ep.ru.key"), "primary", () => addKey(gs[0].id), { md: true, icon: "plus" });
        out.push(el("div", { class: "kk-ru2__btns", "data-hold-row": "rut:top" }, addG, addK));
      }
      out.push(ruScheme());
      renderRuCards();
      if (!gs.length) { out.push(ruEmpty()); if (ruCardsBox.childNodes.length) out.push(ruCardsBox); return out; }
      const loose = list.filter((r) => ids.indexOf(r.group) < 0);
      out.push(el("div", { class: "kk-ru2" }, ruCardsBox, ruExitsCard(loose, phone)));
      return out;
    });
    ruBox = top;
    root.append(top);
    const nv = K.navState();
    if (nv.focus && /^g-[0-9a-f]{6}$/.test(nv.focus)) K.loadAll(["policy"]).then(() => { const g = groupOf(nv.focus); if (g && (g.role || "abroad") === "ru") focusGroup(nv.focus); });
    // «Кто использует» — из GET /api/rules: раздел «Выходы» его не читает сам
    if (!(K.R.rules && (K.R.rules.loaded || K.R.rules.run))) K.loadAll(["rules"]);
  }
  // для подменю «Выходов»: число российских групп и жёлтый тон, если хоть одна на последнем шаге (HANDOFF «Где»)
  function ruSummary() {
    const gs = ruGroups();
    return { n: gs.length, warn: gs.some((g) => { const nw = ruNow(g); return !nw.exit && !nw.tier && !nw.empty; }) };
  }

  K.part(ID, {
    build,
    buildRu,
    ruSummary,
    openExit,
    addGroup: addGroupDialog,
    openProbeTargets: openProbeTargetsDialog,
    // несохранённые правки вкладки: вопрос при уходе (меню, вкладки раздела, закрытие страницы)
    dirty: anyDirty,
    dirtyGroup: dirtyOf,
    // «Сохранить» из вопроса при уходе: формы вкладки по одной (каждая — своей полосой, со своей версией); после записи —
    // перечитать, чтобы следующая форма перекладывалась на свежую rev, а не получила 409. true — правок не осталось
    // Не удалось (ошибка, список «Применить снова», красное поле) — человек остаётся, а форма, которая не сохранилась,
    // раскрыта и показана: её полоса с причиной видна (свёрнутая карточка полосы не рисует; REV-s1-t8m З-2)
    save() {
      let failed = null;
      const fail = (what) => (ok) => { if (!ok && !failed) failed = what; return ok; };
      const jobs = Object.keys(forms).filter(dirtyOf).map((gid) => () => (forms[gid] && forms[gid].sb ? forms[gid].sb.save() : Promise.resolve(false))
        .then(fail(gid)).then((ok) => (ok ? K.loadAll(["policy", "exits"]).then(() => { syncForms(); return true; }) : false)));
      if (exDirty()) jobs.push(() => (exForm && exForm.sb ? exForm.sb.save() : Promise.resolve(false)).then(fail("exit")));
      return jobs.reduce((p, job) => p.then((ok) => (ok ? job() : false)), Promise.resolve(true)).then((ok) => {
        renderAll();
        if (failed) showFailed(failed);
        return ok && !anyDirty();
      });
    },
    // «Не сохранять»: правки форм вкладки пропадают
    discard() { Object.keys(forms).forEach((gid) => { delete forms[gid]; }); exForm = null; },
    leave() { cardsBox = null; ruBox = null; ruCardsBox = null; clearTimeout(SQ.timer); SQ.timer = null; SQ.seq += 1; if (SQ.off) { SQ.off(); SQ.off = null; }
      Object.keys(LAY_UNDO).forEach((g) => { if (!LAY_UNDO[g].busy) delete LAY_UNDO[g]; }); },   // Н-131: ушли со страницы — строки «Вернуть как было» нет
    // «Тест скорости — общее на сервер» для «Настройки › Проверка сервера» (круг 1 Т1): карточка, её правки и «Сохранить»
    speedCard: (o) => speedCard(o),
    speedDirty: () => speedDirty(),
    // не сохранилось (красное поле, список «Применить снова») — карточка раскрыта, её полоса с причиной видна
    speedSave: () => (speedDirty() && speedForm.sb ? speedForm.sb.save().then((ok) => {
      if (!ok && !speedForm.open) { speedForm.open = true; if (speedForm.draw) speedForm.draw(); }
      return ok;
    }) : Promise.resolve(true)),
    speedDiscard: () => { speedForm.base = null; speedForm.draft = null; speedForm.sb = null; speedForm.bad = {}; speedForm.list = []; },
  });
  // закрытие или обновление вкладки с правками форм — окно браузера; на «Российских» карточки в ruCardsBox, а cardsBox = null
  // (leave() при переходе «Группы» → «Российские»; REV-3312 З-1)
  function unloadGuard(ev) { if ((cardsBox || ruCardsBox) && anyDirty()) { ev.preventDefault(); ev.returnValue = ""; } }
  window.addEventListener("beforeunload", unloadGuard);
})();
