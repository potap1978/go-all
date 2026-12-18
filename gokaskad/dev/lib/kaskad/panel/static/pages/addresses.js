/* Kaskad 3.3.7.15 — «Настройки › Сервер › Адреса сервера» (SPEC-R1 §3 F10–F13, F12а; Claude Design «Адреса сервера» r1,
   export-2026-10-31-addresses-r1: HANDOFF-addresses.md, css/addresses.css → addresses.css). Часть ядра: K.loadPart
   ("addresses") грузит pages/addresses-i18n-ru.js (+ -en.js), этот файл; он регистрирует часть через K.part().

   Что рисует (сверху вниз; правило владельца «сначала графика, потом цифры»):
   - полосы над блоком: шлюз выключен (С10), префикс IPv6 сменился — событие ленты ip6_prefix_changed (С6);
   - «Адреса»: полоса ролей (колонка на адрес: приём · выдача IPv6 · выход · панель, у IPv6 — срок жизни), условные
     знаки, список с общими колонками (строка раскрывается: дорожки, «Приём» — gx-seg с замками, «Для выхода» —
     gx-sw, цифры gx-kv), низ — «Проверить заново», «Проверено …», «Сбросить выбор»;
   - «Выдача» (есть IPv6): у каких протоколов строка IPv6, переключатель, почему так;
   - «Выход» (≥ 2 адресов IPv4): схема «наши адреса → напрямую, выходы, сервер», «Сайты видят», выбор адресов.
   Один адрес IPv4 и нет IPv6 — «Адрес сервера» и подсказка (С1). Загрузка — скелет (С8), ошибка — полоса (С9).
   Телефон: полоса — в своей карточке, адреса — строки gx-mrow группами, адрес — деталь во весь экран (шапка
   панели прячется: K.rehead, phoneDetail), окна — те же gx-dlg.

   Данные: GET /api/gw/addresses (compose: addresses, addresses6, checked_at; mip — приём, выход, «напрямую», выдача;
   page — строки с кодами состояний; ver), ресурсы ядра R.exits (имена выходов) и R.gw (шлюз, домен). Записи —
   K.API.addresses.* с ver из чтения; 409 need: "confirm" — окно «было → станет», «Что изменится» (строки панели и
   последствия сервера по одному) и тот же запрос с yes: true; 409 object_changed — перечитать и сказать; другой 409 —
   окно отказа с текстом сервера. Атрибутов style в разметке нет (CSP): доли, места узлов схемы и --cols — CSSOM.
   «Разнести выходы по адресам» (F12б, POST …/spread) — в «Выходе», последним; подпись «xray перезапустится» — один раз
   на блок (REV-3315-b3 П-5, решение координатора Д2): у переключателя «Для выхода» раскрытой строки и строкой «Выхода»;
   предупреждение mip.route_out — в «Выходе» (REV-3315-b3 З-2).
   Доводка Д2 (stand/logs/D-3315-view-adr.md): «eth0 · второй адрес» (addresses[].secondary), «IPv6 выключен в ядре»
   (ipv6_off) отдельно от «IPv6 нет», без IPv6 — в полосе нет дорожек «Выдача IPv6» и «Срок IPv6»; подпись колонки
   полосы — полный адрес, пока входит в колонку (fitMap); «На этом же интерфейсе» — переносом.
   3.3.7.17 «Несколько IP» (SPEC-R4 §3, §10, Ш7а; Claude Design kaskad-mip r1 — HANDOFF-mip.md, css/mip.css → addresses.css;
   решения координатора D-3317-mip-r1.md): номер «адрес N» (page.v4/v6[].n) — значком в полосе и списке; «Приём» у
   IPv4 тоже из трёх (accept_give · reserve · off, PUT …/role) с замками host_role, no_route, gone; дорожка «Выдача» — у
   всех адресов; колонка «Пользователи» — число из give.items[].users (доля — одной графикой, полосой в «Выдаче»; в
   полосе ролей её нет, легенда без чисел). «Выдача» (give GET): «Пользователи по адресам», «Как раздавать» (one · mix ·
   all), «Строки IPv6» (on · off), «Кто какой адрес берёт», «Забрали новое» (give.seen); один выдаваемый — строкой.
   Смена роли и режима — сначала прогон ?dry=1, затем окно «Что изменится» (А4: полоски «сейчас / после» по адресам,
   последствия, «Выдать заново» списком, «Как вернуть»; у «Не принимать» основная кнопка — «Оставить в резерве»), запись
   с yes — только если прогон её просил; ничего не меняется — запись сразу. give: null (сервер не собрал блок) — без
   «Выдачи», строка warnings — полосой. */
"use strict";

(() => {
  const K = window.KaskadPanel;
  if (!K) return;
  const { el, t, U } = K;
  const NS = "http://www.w3.org/2000/svg";
  const arr = (v) => (Array.isArray(v) ? v : []);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const TAG = "gx-chip gx-chip--tag gx-chip--tiny", TW = "gx-chip gx-chip--warning gx-chip--tiny", TD = "gx-chip gx-chip--danger gx-chip--tiny";
  const X = (k) => "kk-adr-map__x" + (k ? " is-" + k : "");
  // «Кто какой адрес берёт» (ТЗ §3.8): [имя, IPv4 по выдаче, строка IPv6]; остальные — на адресе для клиентов
  const PL = [["VLESS Reality", 1, 1], ["Hysteria2", 1, 1], ["WireGuard", 1, 1], ["AmneziaWG", 1, 1], ["OpenVPN", 1, 0], ["VLESS TLS", 0, 0], ["IKEv2", 0, 0]];
  const MODES = [["one", "adr.mode.one", "adr.mode.oneD", "adr.dlg.mode.one", "adr.btn.mode.one"], ["mix", "adr.mode.mix", "adr.mode.mixD", "adr.dlg.mode.mix", "adr.btn.mode.mix"],
    ["all", "adr.mode.all", "adr.mode.allD", "adr.dlg.mode.all", "adr.btn.mode.all"]];
  const ROLE = { accept_give: "give", reserve: "reserve", off: "off" };            // код «Приёма» строки → роль PUT …/role
  // почему записанный адрес не выдаётся (give.items[].why, CONTRACT-3317-give §3)
  const WHY = { off: "adr.give.why.off", gone: "adr.give.why.gone", no_route: "adr.give.why.no_route", deprecated: "adr.give.why.deprecated",
    no_route6: "adr.give.why.no_route6", echo_other: "adr.give.why.echo_other", host_dns: "adr.give.why.host_dns", dark: "adr.give.why.dark" };
  const ROTATE_PRESETS = [7, 14, 30, 90];
  const KIND_T = ["wg", "awg1", "awg2", "awg3", "l2tp", "pptp", "sstp", "ikev2", "openvpn", "ocserv", "socks5", "vless", "hy2"];
  const SCH_ROW = 44, SCH_MAX = 6;                         // схема «Выхода»: строка справа 44 px, строк не больше 6
  const VLESS_FPS = ["safari", "chrome", "firefox", "ios", "android", "edge", "360", "qq", "random", "randomized", "randomizednoalpn"];
  const VLESS_FP_RND = ["random", "randomized", "randomizednoalpn"];
  const VLESS_ALPNS = ["http/1.1", "h2", "h2,http/1.1"];
  const FP_LABELS = { chrome: "Chrome", firefox: "Firefox", safari: "Safari", ios: "iOS", android: "Android", edge: "Edge", "360": "360", qq: "QQ",
    randomized: "Randomized", randomizednoalpn: "Randomized no ALPN" };

  // ── состояние части ─────────────────────────────────────────────────────────────────────────────────────────────
  const FILTERS = [
    ["all", "adr.flt.all"],
    ["v4", "adr.gV4flt"],
    ["v6", "adr.gV6flt"],
    ["give", "adr.flt.give"],
    ["off", "adr.flt.off"],
  ];
  const COL_DEFS = [
    ["tags", "t", "adr.col.tags"],
    ["users", "u", "adr.col.users"],
    ["listen", "l", "adr.col.listen"],
    ["give", "g", "adr.col.giveCol"],
    ["out", "o", "adr.col.egress"],
  ];
  const S = { doc: null, err: null, loading: false, seq: 0, host: null, open: "", det: "", busy: false, unsub: null, ev: null, asked: false,
    filter: "all", colsOpen: false, cols: { tags: true, users: true, listen: true, give: true, out: true },
    egressOff: {},
    vless: { doc: null, fp: "", alpn: "", busy: false, absent: false, seq: 0 } };
  let colsDocFn = null, colsKeyFn = null;

  // ── IPv6: полная запись и /64 (префикс в «Цифрах», событие смены префикса) ───────────────────────────────────────
  function v6groups(ip) {
    const s = String(ip || "").toLowerCase().split("%")[0];
    if (s.indexOf(":") < 0) return null;
    const [a, b] = s.split("::");
    const ha = a ? a.split(":") : [], hb = b !== undefined && b ? b.split(":") : [];
    const fill = s.indexOf("::") >= 0 ? 8 - ha.length - hb.length : 0;
    const g = ha.concat(new Array(Math.max(0, fill)).fill("0"), hb).map((x) => parseInt(x || "0", 16));
    return g.length === 8 && g.every((x) => x >= 0 && x <= 0xffff) ? g : null;
  }
  function v6str(g) {
    let bs = -1, bl = 0;
    for (let i = 0; i < 8;) { if (g[i]) { i++; continue; } let j = i; while (j < 8 && !g[j]) j++; if (j - i > bl && j - i > 1) { bs = i; bl = j - i; } i = j; }
    const h = g.map((x) => x.toString(16));
    return bs < 0 ? h.join(":") : h.slice(0, bs).join(":") + "::" + h.slice(bs + bl).join(":");
  }
  const net64 = (ip) => { const g = v6groups(ip); return g ? v6str(g.slice(0, 4).concat([0, 0, 0, 0])) + "/64" : ""; };
  const pfxOf = (ip, n) => { const g = v6groups(ip); if (!g) return ""; const bits = Math.max(0, Math.min(128, n || 64)), out = g.slice();
    for (let i = 0; i < 8; i++) { const keep = Math.max(0, Math.min(16, bits - i * 16)); out[i] = keep >= 16 ? out[i] : keep <= 0 ? 0 : out[i] & (0xffff << (16 - keep)) & 0xffff; }
    return v6str(out) + "/" + bits; };
  const isV6 = (ip) => String(ip || "").indexOf(":") >= 0;

  // ── данные документа ─────────────────────────────────────────────────────────────────────────────────────────────
  const doc = () => S.doc;
  const mip = () => (S.doc && isObj(S.doc.mip) ? S.doc.mip : {});
  const page = () => (S.doc && isObj(S.doc.page) ? S.doc.page : { v4: [], v6: [] });
  const rows4 = () => arr(page().v4).filter((r) => isObj(r) && r.ip);
  const rows6 = () => arr(page().v6).filter((r) => isObj(r) && r.ip);
  const has = (r, c) => arr(r && r.codes).indexOf(c) >= 0;
  // «Приём» строки: accept_give | reserve | off; "accept" (до 3.3.7.17 у IPv4 — «принимать», без выдачи) — «только принимать»
  const inCode = (r) => { const c = arr(r && r.codes)[0] || "off"; return c === "accept" ? "reserve" : c; };
  const a4 = (ip) => arr(S.doc && S.doc.addresses).find((x) => isObj(x) && x.ip === ip) || {};
  const a6 = (ip) => arr(S.doc && S.doc.addresses6).find((x) => isObj(x) && x.ip === ip) || {};
  const gone = (r) => has(r, "gone");
  const exRows = () => (K.R.exits && K.R.exits.loaded && K.R.exits.data ? arr(K.R.exits.data.rows) : []);
  // имя протокола — как exits.PROTO_TITLES сервера: «Hysteria2», не заглавными (бриф fix-groups-exits п. 6)
  const PROTO_TITLE = { vless: "VLESS", hysteria2: "Hysteria2", shadowsocks: "Shadowsocks", trojan: "Trojan", vmess: "VMess", trusttunnel: "TrustTunnel", socks5: "SOCKS5", http: "HTTP" };
  const protoText = (r) => { const p = String(r.proto || (r.kind === "xray" ? "vless" : r.kind) || ""); return PROTO_TITLE[p] || p; };
  const kindText = (r) => (r.kind === "awg" ? "AmneziaWG" : r.wg ? "WireGuard" : protoText(r));
  const exTitle = (r) => r.name + (kindText(r) ? " · " + kindText(r) : "");
  const srcOf = (id) => { const x = arr(mip().exits).find((e) => isObj(e) && e.id === id); return x && x.src ? String(x.src) : "main"; };
  const primary = () => String(mip().primary || (rows4().find((r) => a4(r.ip).primary) || {}).ip || "");
  const directIp = () => { const d = mip().direct; return isObj(d) && d.ip ? String(d.ip) : ""; };
  const directOn = () => { const d = mip().direct; return isObj(d) && !!d.on; };
  const outOk = (r) => !!r && !gone(r) && inCode(r) !== "off" && !S.egressOff[r.ip] && r.out !== false;
  function egressOn(r) {
    if (!r || gone(r) || inCode(r) === "off" || S.egressOff[r.ip]) return false;
    if (isV6(r.ip)) return false;
    return r.out !== false;
  }
  const gwOff = () => !!(K.R.gw && K.R.gw.data && K.R.gw.data.enabled === false);
  // домен сайта (in_dns — среди его записей A / AAAA при последней проверке), иначе домен для клиентов
  const domainName = () => { const s = K.R.site && K.R.site.data, c = K.R.gw && K.R.gw.data && K.R.gw.data.clients;
    return s && s.domain ? s.name || s.domain : c && c.domain ? c.name || c.domain : ""; };
  const give6 = () => (isObj(mip().give6) ? mip().give6 : { ip: null, on: false, why: null });
  const shortList = (xs) => (xs.length <= 1 ? xs.join("") : t("adr.and", { a: xs.slice(0, -1).join(", "), b: xs[xs.length - 1] }));

  // ── выдача 3.3.7.17 (GET give, CONTRACT-3317-give §9): режим, «Строки IPv6», элементы с номерами; null — не собран ─────
  const G = () => (S.doc && isObj(S.doc.give) ? S.doc.give : null);
  const gItems = () => arr(G() && G().items).filter((x) => isObj(x) && (x.fam === 4 || x.fam === 6));
  const gHost = () => (G() && isObj(G().host) ? G().host : {});
  const domHost = () => !!G() && !gHost().ip && !!gHost().host;          // адрес для клиентов — домен
  const byIp = (ip) => gItems().find((x) => x.ip === ip) || null;
  const acts = (x) => !!x && (x.acts === true || x.client === true);
  const noRoute4 = (r) => !isV6(r.ip) && !gone(r) && a4(r.ip).route_ok === false;
  // адрес для клиентов (сервер: give.is_host — сам адрес или IPv4 из A-записи его домена): «Приём» только «принимать и
  // выдавать», резерв и «не принимать» — отказ host_role. Строка IPv4 «принимать и выдавать» без своего элемента выдачи —
  // это он (addresses.page: в выдаче или is_host)
  function hostRow(r) {
    if (isV6(r.ip)) return !!G() && gHost().ip === r.ip;
    if (has(r, "lock_host")) return true;
    const it = byIp(r.ip);
    if (it) return it.client === true || it.why === "host_dns";
    return !!G() && inCode(r) === "accept_give";
  }
  const dnsRow = (r) => domHost() && !isV6(r.ip) && !has(r, "lock_host") && hostRow(r);   // «в A-записи домена»
  // элемент выдачи строки; адрес для клиентов — домен: его элемент у единственной строки из A-записи (две — ни у одной)
  function gi(r) {
    if (dnsRow(r)) return rows4().filter(dnsRow).length === 1 ? gItems().find((x) => x.client === true) || null : null;
    return byIp(r.ip);
  }
  function dropDarkOn() {
    if (S.doc && typeof S.doc.drop_dark === "boolean") return S.doc.drop_dark;
    if (S.doc && isObj(S.doc.drop_dark) && typeof S.doc.drop_dark.on === "boolean") return S.doc.drop_dark.on;
    const g = G();
    if (g && typeof g.drop_dark === "boolean") return g.drop_dark;
    if (g && isObj(g.drop_dark) && typeof g.drop_dark.on === "boolean") return g.drop_dark.on;
    return true;
  }
  function rotateDays() {
    const g = G();
    const raw = g && g.rotate !== undefined ? g.rotate : (S.doc && S.doc.rotate);
    if (typeof raw === "number" && raw >= 1 && raw <= 90) return Math.floor(raw);
    if (isObj(raw) && typeof raw.every_d === "number" && raw.every_d >= 1 && raw.every_d <= 90) return Math.floor(raw.every_d);
    return null;
  }
  function rotateChoices(cur) {
    const days = ROTATE_PRESETS.slice();
    if (typeof cur === "number" && cur >= 1 && cur <= 90 && days.indexOf(cur) < 0) {
      days.push(cur);
      days.sort((a, b) => a - b);
    }
    return days;
  }
  function darkRec(r) {
    if (!r || hostRow(r)) return null;
    if (r.dark === true || r.why === "dark" || has(r, "dark")) return { ip: r.ip, n: r.n };
    const it = gi(r);
    if (it && (it.dark === true || it.why === "dark")) return it;
    const g = G();
    const dList = [].concat(arr(g && g.dark), arr(S.doc && S.doc.dark));
    const hit = dList.find((x) => (typeof x === "string" && x === r.ip)
      || (isObj(x) && ((x.ip && x.ip === r.ip) || (r.n != null && x.n === r.n))));
    if (hit) return isObj(hit) ? hit : { ip: r.ip, n: r.n };
    const gp = arr(S.doc && S.doc.give_plan);
    const gpHit = gp.find((x) => isObj(x) && x.why === "dark" && ((x.ip && x.ip === r.ip) || (r.n != null && x.n === r.n)));
    return gpHit || null;
  }
  const isRowDark = (r) => !!darkRec(r);
  const total = () => gItems().filter((x) => x.fam === 4).reduce((s, x) => s + (Number(x.users) || 0), 0);
  const ipOfN = (n) => { const x = arr(S.doc && S.doc.nums && S.doc.nums.items).find((y) => isObj(y) && y.n === n); return x ? String(x.ip) : ""; };
  const kindName = (k) => (KIND_T.indexOf(k) >= 0 ? t("ibt." + k) : String(k || ""));
  const nameOf = (o) => String((isObj(o) && (o.name || o.id)) || "—");
  // номер «адрес N» значком; без номера — «—» (CONTRACT §2: адрес без номера до следующей записи)
  const numB = (n) => el("span", { class: "kk-mip-n" + (n ? "" : " is-none"), "aria-label": n ? t("adr.num", { n }) : t("adr.nNone") }, n ? String(n) : "—");

  // что идёт с адреса IPv4: «напрямую» (своё или адрес маршрута, пока «напрямую» не действует) и выходы (свой адрес
  // или «по маршруту» — с адреса маршрута)
  function usedBy(ip, full) {
    const prim = primary(), d = directIp(), on = directOn(), out = [];
    if ((on && d === ip) || (!on && ip === prim)) out.push(t("adr.direct"));
    exRows().forEach((x) => { if (isV6(x.host)) return; const s = srcOf(x.id); if (s === ip || (s === "main" && ip === prim)) out.push(full ? exTitle(x) : x.name); });
    return out;
  }
  // короткая подпись колонки: «.10», «::5»; одинаковые хвосты — на группу длиннее («10::5» и «20::5»)
  function shortIps(list) {
    const v4 = list.filter((ip) => !isV6(ip)), v6 = list.filter(isV6), out = {};
    const pick = (ips, f) => { let n = 1; for (; n < 4; n++) { const s = ips.map((ip) => f(ip, n)); if (new Set(s).size === s.length) break; } ips.forEach((ip) => { out[ip] = f(ip, n); }); };
    pick(v4, (ip, n) => "." + ip.split(".").slice(-n).join("."));
    pick(v6, (ip, n) => { const g = v6groups(ip); if (!g) return ip; const last = g[7].toString(16); return n === 1 ? "::" + last : g.slice(4 - n + 1, 4).map((x) => x.toString(16)).join(":") + "::" + last; });
    return out;
  }

  // ── строка адреса: дорожки, огонёк, метки, коротко ───────────────────────────────────────────────────────────────
  // «Выдача» (3.3.7.17 — у IPv4 и IPv6): адрес для клиентов выдаётся всегда; записан, но не действует (give.items[].acts,
  // без give — коды строки) — предупреждением, причина — в раскрытой строке
  function giveLane(r) {
    const ic = inCode(r), it = gi(r);
    if (ic === "accept_give") {
      if (hostRow(r)) return ["on", t("adr.lv.giveHost")];
      const idle = it ? !acts(it) : gone(r) || has(r, "deprecated") || has(r, "no_route6");
      return idle ? ["warn", t("adr.lv.giveIdle")] : ["on", t("adr.lv.give")];
    }
    if (has(r, "echo_other")) return ["", t("adr.lv.giveEcho")];
    return ["", t(ic === "reserve" ? "adr.lv.reserve" : "adr.lv.no")];
  }
  function lanes(r) {
    const v6 = isV6(r.ip), g = gone(r), ic = inCode(r);
    const inL = g ? ["bad", t("adr.lv.gone")] : ic === "off" ? ["", t("adr.lv.off")] : ["on", t("adr.lv.accepts")];
    const giveL = giveLane(r);
    const used = v6 ? [] : usedBy(r.ip);
    const outL = v6 ? ["na", t("adr.lv.v4only")] : used.length ? ["on", t("adr.lv.outList", { list: shortList(used) })] : ["", t("adr.lv.no")];
    const panL = has(r, "lock_panel") ? ["on", t("adr.lv.panel")] : ["", t("adr.lv.no")];
    return [["in", inL], ["give", giveL], ["out", outL], ["panel", panL]];
  }
  const dotCls = (r) => "kk-adr-r__d" + (gone(r) ? " kk-adr-r__d--bad" : has(r, "no_route6") || has(r, "deprecated") || has(r, "echo_other") || noRoute4(r) || isRowDark(r) ? " kk-adr-r__d--warn" : inCode(r) === "off" ? " kk-adr-r__d--off" : "");
  function tags(r) {
    const out = [];
    const add = (cls, short, full, lock) => out.push({ cls, t: short, full: full || short, lock: !!lock });
    if (has(r, "lock_host")) add(TAG, t("adr.tag.lock_host"), t("adr.full.lock_host"));
    if (dnsRow(r)) add(TAG, t("adr.tag.host_dns", { dom: gHost().host }), t("adr.full.host_dns"));
    else if (!isV6(r.ip) && a4(r.ip).in_dns === true) add(TAG, t("adr.tag.in_a"), t("adr.full.in_a"));
    if (isRowDark(r)) add(TW, t("adr.tag.dark"), t("adr.full.dark"));
    if (noRoute4(r)) add(TW, t("adr.tag.no_route"));
    if (has(r, "route_src")) add(TAG, t("adr.tag.route_src"), t("adr.full.route_src"));
    if (has(r, "direct")) add(TAG, t("adr.tag.direct"), t("adr.full.direct"));
    if (has(r, "lock_panel")) add(TAG, t("adr.tag.lock_panel"), t("adr.full.lock_panel"), true);
    if (has(r, "lock_aaaa")) add(TAG, t("adr.tag.lock_aaaa"), t("adr.full.lock_aaaa"));
    if (has(r, "deprecated")) { const s = typeof r.hours === "number" ? t("adr.tag.deprecatedH", { n: r.hours }) : t("adr.tag.deprecated"); add(TW, s, s); }
    else if (has(r, "dynamic")) add(TAG, t("adr.tag.dynamic"));
    if (has(r, "echo_other")) add(TW, t("adr.tag.echo_other", { ip: r.seen_as || "?" }));
    if (gone(r)) add(TD, t("adr.tag.gone"));
    return out;
  }
  const inShort = (r) => t("adr.inS." + inCode(r));
  // «Пользователи»: сколько пользователей микс даёт адресу (give.items[].users); IPv6 — «у N из всех»; не выдаётся — «—»
  function usersShort(r) {
    const it = gi(r);
    if (inCode(r) !== "accept_give" || !acts(it)) return "—";
    return isV6(r.ip) ? t("adr.ub.v6n", { n: Number(it.users) || 0, all: total() }) : String(Number(it.users) || 0);
  }
  const outShort = (r) => t(egressOn(r) ? "adr.out.yes" : "adr.out.no");
  function life(r) {
    const a = a6(r.ip);
    if (has(r, "deprecated")) { const h = typeof r.hours === "number" ? r.hours : 0; return { cls: "kk-adr-life is-dep", w: Math.max(4, Math.min(100, Math.round(h / 24 * 100))), t: t("adr.life.dep", { n: h }), ts: t("adr.life.depS", { n: h }) }; }
    if (has(r, "dynamic") || a.dynamic) return { cls: "kk-adr-life is-dyn", w: 100, t: t("adr.life.dyn"), ts: t("adr.life.dynS") };
    return { cls: "kk-adr-life", w: 100, t: t("adr.life.static"), ts: t("adr.life.staticS") };
  }
  // «подпись — значение» как в макете: значение, отметка ✓ / ✗ и ссылка — рядом в ячейке значения; выбор — вместо текста
  const kvEl = (rows) => el("div", { class: "gx-kv" }, rows.map((r) => el("div", { class: "gx-kv__row" }, el("span", { class: "gx-kv__k", text: r.k }),
    el("span", { class: "gx-kv__v" + (r.mono ? " gx-kv__v--mono" : " gx-kv__v--wrap") }, r.sel || r.node || el("span", { class: "gx-kv__text", title: r.mono ? String(r.v) : null }, String(r.v), r.s ? el("small", { text: r.s }) : null),
      r.sel && r.s ? el("span", { class: "gx-hint", text: r.s }) : null, r.mk || null, r.link || null), el("span", { class: "gx-kv__end" }))));
  const chip = (g) => el("span", { class: g.cls, title: g.full }, g.t, g.lock ? K.icon("lock", 14) : null);   // шкала 14 / 16 / 20 / 24 (D-3317-mip-r1, решение 5)
  const why = (ic, text, id) => el("p", { class: "kk-adr-why", id: id || null }, K.icon(ic, 14), el("span", { text }));
  function backDarkBtn(r, attrName) {
    const btn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary kk-adr-back-btn",
      "aria-label": t("adr.backDarkAria", { ip: r.ip }),
      [attrName || "data-adr-back"]: r.ip,
    }, K.icon("arrow-rotate-right", 14), el("span", { text: t("adr.backDark") }));
    btn.addEventListener("click", (ev) => {
      if (ev && ev.stopPropagation) ev.stopPropagation();
      if (S.busy) return;
      restoreDark(r);
    });
    return btn;
  }

  // ── полоса ролей ─────────────────────────────────────────────────────────────────────────────────────────────────
  // без IPv6 на сервере дорожек «Выдача IPv6» и «Срок IPv6» нет (у IPv4 они пустые), знака «не бывает» — тоже (С2, С3)
  function mapBlock() {
    const v4 = rows4(), v6 = rows6(), sh = shortIps(v4.concat(v6).map((r) => r.ip)), no6 = !v6.length;
    // 3.3.7.17: вторая строка колонки — номер «адрес N»; дорожка «Выдача» — у всех адресов (без IPv6 нет только «Срока
    // IPv6»); доли пользователей здесь нет — она одной графикой в «Выдаче» (D-3317-mip-r1, решение 1)
    const lg = el("div", { class: "kk-adr-map__lg", "aria-hidden": "true" }, ["", "", t("adr.lane.in"), t("adr.lane.give"), t("adr.lane.out"), t("adr.lane.panel"), t("adr.lane.addr"), no6 ? null : t("adr.lane.life")]
      .filter((x) => x !== null).map((x) => el("span", { text: x })));
    const col = (r, gh, g) => {
      const L = lanes(r), lf = isV6(r.ip) ? life(r) : null;
      const label = r.ip + (r.n ? " · " + t("adr.num", { n: r.n }) : "") + ": " + L.map((p) => t("adr.lane." + p[0]) + " — " + p[1][1]).join("; ") + (lf ? "; " + t("adr.lane.life") + " — " + lf.t : "");
      const b = el("button", { type: "button", class: "kk-adr-map__c" + (g ? " is-g" : "") + (S.open === r.ip ? " is-cur" : "") + (gone(r) ? " is-gone" : ""), "aria-label": label, "data-adr-col": r.ip },
        el("span", { class: "kk-adr-map__gh", text: gh }), el("span", { class: "kk-mip-mapn" }, numB(r.n)), L.map((p) => el("i", { class: X(p[1][0]) })),
        el("span", { class: "kk-adr-map__ip", text: r.ip, title: r.ip }), el("span", { class: "kk-adr-map__ips", text: sh[r.ip] || r.ip, title: r.ip }));
      if (lf) {
        const bar = el("i");
        bar.style.width = lf.w + "%";
        b.append(el("span", { class: lf.cls }, el("span", { class: "kk-adr-life__b" }, bar), el("span", { class: "kk-adr-life__t", text: lf.t }), el("span", { class: "kk-adr-life__ts", text: lf.ts })));
      }
      b.addEventListener("click", () => openRow(r.ip, true));
      return b;
    };
    const cols = v4.map((r, i) => col(r, i === 0 ? t("adr.gV4", { n: v4.length }) : "", false))
      .concat(v6.map((r, i) => col(r, i === 0 ? t("adr.gV6", { n: v6.length }) : "", i === 0)));
    const key = el("p", { class: "kk-adr-key" }, [["on", "adr.key.on"], ["", "adr.key.off"], ["na", "adr.key.na"], ["bad", "adr.key.gone"]].filter((k) => !(no6 && k[0] === "na"))
      .map((k) => el("span", {}, el("i", { class: X(k[0]) }), t(k[1]))));
    return el("div", { class: "kk-adr-mapw" + (K.isPhone() ? " gx-card" : "") }, el("div", { class: "kk-adr-map" + (no6 ? " is-no6" : ""), role: "group", "aria-label": t("adr.mapAria") }, lg, cols), key);
  }

  // ── раскрытая строка ─────────────────────────────────────────────────────────────────────────────────────────────
  // «Интерфейс»: «eth0 · второй адрес» (addresses[].secondary, только IPv4) — строка цифр и подзаголовок адреса на
  // телефоне берут одно значение (кадр М3)
  const ifaceText = (r) => { const v6 = isV6(r.ip), A = v6 ? a6(r.ip) : a4(r.ip);
    return (A.iface || r.iface || "—") + (!v6 && A.secondary === true ? " · " + t("adr.kv.second") : ""); };
  let whySeq = 0;
  // «Приём» строки (3.3.7.17 — из трёх и у IPv4, ТЗ §3.1, §3.5): значения, замки и причины строкой под выбором. Замки —
  // те же отказы сервера, заранее: адрес для клиентов — только «принимать и выдавать» (host_role); IPv4 без пути наружу
  // не выдаётся (no_route); адреса нет на сервере — принимать на нём нельзя, из выдачи уйти можно (резерв); IPv6 —
  // правила выдачи IPv6 (echo_other, deprecated, no_route6). Записан, но не действует (give.items[].acts) — причина.
  // -> {opts, lock: {значение: true}, whys: [{o: [значения под замком], ic, k, v}]}
  function inModel(r) {
    const v6 = isV6(r.ip), g = gone(r), ic = inCode(r), host = hostRow(r), it = gi(r);
    const lock = {}, whys = [];
    const add = (o, ic2, k, v) => { whys.push({ o, ic: ic2, k, v: v || {} }); o.forEach((x) => { lock[x] = true; }); };
    if (host) add(["reserve", "off"], "lock", "adr.lock.hostRole");
    if (ic !== "off" && has(r, "lock_panel")) add(["off"], "lock", "adr.lock.panel", { ip: r.ip });
    if (g) add(["accept_give", "reserve"].filter((o) => o !== ic && !(o === "reserve" && ic === "accept_give")), "lock", "adr.lock.gone", { ip: r.ip });
    else if (ic !== "accept_give") {
      if (v6 && has(r, "echo_other")) add(["accept_give"], "lock", "adr.lock.echo", { ip: r.ip, seen: r.seen_as || "?" });
      else if (v6 && has(r, "deprecated")) add(["accept_give"], "lock", "adr.lock.dep", { ip: r.ip });
      else if (v6 && has(r, "no_route6")) add(["accept_give"], "lock", "adr.lock.noRoute", { ip: r.ip });
      else if (noRoute4(r) && !host) add(["accept_give"], "lock", "adr.lock.noRouteGive", { ip: r.ip });
    }
    if (ic === "accept_give" && !host && !g && it && !acts(it) && WHY[it.why]) add([], "triangle-exclamation", "adr.give.idle", { why: t(WHY[it.why]) });
    return { opts: ["accept_give", "reserve", "off"], lock, whys };
  }
  function detBlock(r) {
    const v6 = isV6(r.ip), g = gone(r), ic = inCode(r), A = v6 ? a6(r.ip) : a4(r.ip), it = gi(r);
    const lanesEl = el("div", { class: "kk-adr-lanes" }, lanes(r).map((p) => el("div", { class: "kk-adr-lane" + (p[1][0] === "on" ? "" : " is-off") },
      el("i", { class: X(p[1][0]) }), el("span", { class: "kk-adr-lane__k", text: t("adr.lane." + p[0]) }), el("span", { class: "kk-adr-lane__v", text: p[1][1] }))));
    // «Приём»: значения, замки с причиной (кнопка в фокусе, aria-disabled, aria-describedby — на причину), причины строками
    const im = inModel(r), ids = {};
    const whys = im.whys.map((w) => { const id = "adrw" + (++whySeq); w.o.forEach((o) => { ids[o] = (ids[o] ? ids[o] + " " : "") + id; }); return why(w.ic, t(w.k, w.v), id); });
    const seg = el("div", { class: "gx-seg", role: "group", "aria-label": t("adr.fIn") }, im.opts.map((o) => {
      const dis = !!im.lock[o];
      // «в AAAA-записи»: «Не принимать» спросит подтверждение — подсказка у кнопки
      const tip = o === "off" && ic !== "off" && has(r, "lock_aaaa") ? t("adr.lock.aaaa", { ip: r.ip }) : null;
      const b = el("button", { type: "button", "aria-pressed": String(o === ic), "aria-disabled": dis ? "true" : "false", "aria-describedby": dis ? ids[o] || null : null, "data-adr-in": o, title: tip },
        dis ? K.icon("lock", 14) : null, t("adr.seg." + o));
      // кадр Д5 (D-3315-view-adr-r3): щелчок выбор не переключает — пока открыто подтверждение, нажатым остаётся прежнее
      // значение в обычном виде gx-seg (затемнение приглушает его вместе со страницей); «Отмена» — ничего не меняется,
      // согласие — нажатым станет новое, когда ответит сервер (reload перерисует строку)
      b.addEventListener("click", () => { if (dis || o === ic || S.busy) return; setIn(r, o); });
      return b;
    }));
    const darkBar = isRowDark(r) ? el("div", { class: "kk-adr-det__dark" },
      el("span", { class: "kk-adr-det__darkt" }, K.icon("triangle-exclamation", 14), el("span", { text: t("adr.full.dark") })),
      backDarkBtn(r, "data-adr-det-back")) : null;
    const fIn = el("div", { class: "kk-adr-f" }, el("span", { class: "kk-adr-f__l", text: t("adr.fIn") }), seg, whys, darkBar);
    let fOut;
    if (v6) fOut = el("div", { class: "kk-adr-f" }, el("span", { class: "kk-adr-f__l", text: t("adr.fOut") }), el("span", { class: "kk-adr-f__na", text: "—" }), why("circle-info", t("adr.v6noOut")));
    else {
      const used = usedBy(r.ip), on = egressOn(r), disOut = g || ic === "off";
      const d = used.length ? t("adr.swOutNow", { list: shortList(used) }) : t("adr.swOutNone");
      const wid = g ? "adrw" + (++whySeq) : null;
      const sw = el("button", { type: "button", class: "gx-sw", role: "switch", "aria-checked": String(on), "aria-disabled": disOut ? "true" : "false", "aria-describedby": wid, "data-adr-out": r.ip },
        el("span", { class: "gx-sw__t" }, el("span", { text: t("adr.swOut") }), el("span", { text: d + (has(r, "route_src") ? " " + t("adr.swOutRoute") : "") + " " + t("adr.xrayD") })), el("span", { class: "gx-track" }));
      sw.addEventListener("click", () => { if (disOut || S.busy) return; setOut(r, !on); });
      fOut = el("div", { class: "kk-adr-f" }, el("span", { class: "kk-adr-f__l", text: t("adr.fOut") }), sw, g ? why("lock", t("adr.lock.outGone"), wid) : null);
    }
    // цифры
    const mk = (ok, text) => el("span", { class: "kk-adr-mk kk-adr-mk--" + (ok ? "ok" : "no") }, K.icon(ok ? "check" : "xmark", 14), text || "");
    const kv = [];
    const row = (k, v, o) => kv.push(Object.assign({ k, v }, o || {}));
    row(t("adr.kv.num"), r.n ? t("adr.num", { n: r.n }) : t("adr.nNone"), r.n ? { s: t("adr.kv.numH") } : {});
    row(t("adr.kv.iface"), ifaceText(r));
    if (v6) row(t("adr.kv.from"), t(A.dynamic || has(r, "dynamic") ? "adr.from.slaac" : "adr.from.static"));
    else row(t("adr.kv.from"), A.origin === "nat" ? t("adr.from.nat", { ip: A.local || "?" }) : A.origin === "manual" ? t("adr.from.manual") : A.origin === "host" ? t("adr.from.host") : t("adr.from.iface"));
    if (!v6 && has(r, "lock_host")) row(t("adr.kv.host"), t("adr.kv.yes"), { link: U.btn(t("adr.hostLink"), "link", () => K.goNav("settings", { tab: "gateway" })) });
    // выдача: сколько пользователей даёт этому адресу микс, у скольких уровней он закреплён, у скольких устройств файлы
    if (ic === "accept_give" && acts(it)) row(t("adr.kv.users"), v6 ? t("adr.ub.v6n", { n: Number(it.users) || 0, all: total() }) : t("adr.usersOf", { n: Number(it.users) || 0, all: total() }));
    if (it && it.pinned > 0) row(t("adr.kv.pinned"), String(it.pinned));
    if (it && it.files > 0) row(t("adr.kv.files"), String(it.files), { s: t("adr.kv.filesH") });
    if (v6 && typeof A.prefix === "number") row(t("adr.kv.pfx"), pfxOf(r.ip, A.prefix), { mono: true });
    if (A.in_dns === true && domainName()) row(t("adr.kv.dom"), domainName(), { mk: mk(true, v6 ? "AAAA" : "A") });
    if (v6 && has(r, "echo_other")) row(t("adr.kv.seen"), r.seen_as || "?", { mono: true, mk: mk(false, t("adr.kv.notIt")) });
    const route = v6 ? A.route_ok6 : A.route_ok;
    row(t("adr.kv.path"), route === true ? t("adr.kv.has") : route === false ? t("adr.kv.no") : t("adr.kv.unknown"), route === true || route === false ? { mk: mk(route === true, "") } : {});
    if (!v6) { const u = usedBy(r.ip, true); row(t("adr.kv.exits"), u.length ? u.join(", ") : "—"); }
    const iface = A.iface || r.iface;
    const same = iface ? rows4().concat(rows6()).filter((x) => x.ip !== r.ip && (isV6(x.ip) ? a6(x.ip).iface || x.iface : a4(x.ip).iface || x.iface) === iface).map((x) => x.ip) : [];
    // адреса того же интерфейса — переносом по адресу (обрезанное «203.0.113.11 · 2001:db…» — кадр Д1)
    if (same.length) row(t("adr.kv.same"), "", { node: el("span", { class: "gx-kv__text kk-adr-ips" }, same.map((ip, i) => el("span", { class: "kk-adr-ips__i", text: ip + (i < same.length - 1 ? " ·" : "") }))) });
    return el("div", { class: "kk-adr-det" }, lanesEl, el("div", { class: "kk-adr-ctl" }, fIn, fOut), kvEl(kv));
  }

  // ── таблица, фильтры, «Столбцы ▾» и защитные блокировки (3.4 Video 2) ────────────────────────────────────────────
  function closeColsPop(redraw) {
    if (colsDocFn && typeof document !== "undefined" && typeof document.removeEventListener === "function") {
      document.removeEventListener("mousedown", colsDocFn, true);
      colsDocFn = null;
    }
    if (colsKeyFn && typeof document !== "undefined" && typeof document.removeEventListener === "function") {
      document.removeEventListener("keydown", colsKeyFn, true);
      colsKeyFn = null;
    }
    if (S.colsOpen) {
      S.colsOpen = false;
      if (redraw) paint();
    }
  }
  function toggleColsPop() {
    if (S.colsOpen) { closeColsPop(true); return; }
    S.colsOpen = true;
    paint();
    if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
      colsDocFn = (ev) => {
        const wrap = S.host && typeof S.host.querySelector === "function" ? S.host.querySelector(".kk-adr-cols") : null;
        if (wrap && typeof wrap.contains === "function" && wrap.contains(ev.target)) return;
        closeColsPop(true);
      };
      colsKeyFn = (ev) => {
        if (ev && ev.key === "Escape") {
          if (ev.preventDefault) ev.preventDefault();
          closeColsPop(true);
        }
      };
      document.addEventListener("mousedown", colsDocFn, true);
      document.addEventListener("keydown", colsKeyFn, true);
    }
  }
  function activeListeningCount() {
    return rows4().concat(rows6()).filter((x) => !gone(x) && inCode(x) !== "off").length;
  }
  function listenGuard(r) {
    const ic = inCode(r), on = !gone(r) && ic !== "off";
    if (on) {
      if (has(r, "lock_panel")) return { locked: true, title: t("adr.guard.panelLockT"), msg: t("adr.lock.panel", { ip: r.ip }) };
      if (hostRow(r)) return { locked: true, title: t("adr.dlg.no", { ip: r.ip }), msg: t("adr.lock.hostRole") };
      if (activeListeningCount() <= 1) return { locked: true, title: t("adr.guard.lastListenT"), msg: t("adr.guard.lastListenD", { ip: r.ip }) };
      return { locked: false, title: "", msg: "" };
    }
    if (gone(r)) return { locked: true, title: t("adr.dlg.noAny"), msg: t("adr.lock.gone", { ip: r.ip }) };
    return { locked: false, title: "", msg: "" };
  }
  function giveGuard(r) {
    const ic = inCode(r), on = !gone(r) && ic === "accept_give";
    if (on) {
      if (hostRow(r)) return { locked: true, title: t("adr.guard.lastGiveT"), msg: t("adr.lock.hostRole") };
      if (!domHost()) {
        const allIssued = rows4().concat(rows6()).filter((x) => !gone(x) && inCode(x) === "accept_give").length;
        const v4Issued = rows4().filter((x) => !gone(x) && inCode(x) === "accept_give").length;
        if (allIssued <= 1 || (!isV6(r.ip) && v4Issued <= 1)) {
          return { locked: true, title: t("adr.guard.lastGiveT"), msg: t("adr.guard.lastGiveD", { ip: r.ip }) };
        }
      }
      return { locked: false, title: "", msg: "" };
    }
    const im = inModel(r);
    if (im.lock.accept_give) {
      const w = im.whys.find((x) => x.o.indexOf("accept_give") >= 0) || im.whys[0];
      return { locked: true, title: t("adr.dlg.noAny"), msg: w ? t(w.k, w.v) : t("adr.dlg.noAny") };
    }
    return { locked: false, title: "", msg: "" };
  }
  function egressGuard(r) {
    if (r && isV6(r.ip)) return { locked: true, msg: t("adr.v6noOut") };
    if (gone(r)) return { locked: true, msg: t("adr.lock.outGone") };
    if (inCode(r) === "off") return { locked: true, msg: t("adr.sw.egressOffListen") };
    return { locked: false, msg: "" };
  }
  function onToggleListen(r) {
    if (S.busy) return;
    const on = !gone(r) && inCode(r) !== "off";
    const gd = listenGuard(r);
    if (gd.locked) {
      K.toast(gd.title || t("adr.dlg.noAny"), gd.msg, "warning");
      return;
    }
    if (on) setIn(r, "off");
    else setIn(r, "reserve");
  }
  function onToggleGive(r) {
    if (S.busy) return;
    const on = !gone(r) && inCode(r) === "accept_give";
    const gd = giveGuard(r);
    if (gd.locked) {
      K.toast(gd.title || t("adr.dlg.noAny"), gd.msg, "warning");
      return;
    }
    setIn(r, on ? "reserve" : "accept_give");
  }
  function onToggleEgress(r) {
    if (S.busy) return;
    const gd = egressGuard(r);
    if (gd.locked) {
      K.toast(t("adr.dlg.noAny"), gd.msg, "warning");
      return;
    }
    const next = !egressOn(r);
    if (next) delete S.egressOff[r.ip];
    setOut(r, next);
  }
  function matchFilter(r) {
    const f = S.filter;
    if (f === "v4") return !isV6(r.ip);
    if (f === "v6") return isV6(r.ip);
    if (f === "give") return !gone(r) && inCode(r) === "accept_give";
    if (f === "off") return gone(r) || inCode(r) === "off";
    return true;
  }
  function toolbarBlock() {
    const seg = el("div", { class: "gx-seg kk-adr-filters", role: "group", "aria-label": t("adr.fltAria") }, FILTERS.map((pair) => {
      const f = pair[0];
      const b = el("button", { type: "button", "aria-pressed": String(S.filter === f), "data-adr-filter": f, text: t(pair[1]) });
      b.addEventListener("click", () => { S.filter = f; paint(); });
      return b;
    }));
    const g = G();
    let modeCtrl = null, rotCtrl = null, dropCtrl = null;
    if (g) {
      const curMode = String(g.mode || "mix");
      const sel = el("select", { class: "gx-input kk-adr-bar__sel", "aria-label": t("adr.barGive"), "data-adr-mode-sel": "" },
        MODES.map((m) => el("option", { value: m[0], text: t(m[1]), selected: m[0] === curMode ? true : null })));
      sel.value = curMode;
      sel.addEventListener("change", () => {
        if (S.busy) { sel.value = curMode; return; }
        const pick = MODES.find((m) => m[0] === sel.value);
        if (!pick || pick[0] === curMode) return;
        setMode(pick).then((ok) => { if (!ok) sel.value = curMode; });
      });
      modeCtrl = el("div", { class: "kk-adr-bar__give" },
        el("span", { class: "kk-adr-bar__lbl", text: t("adr.barGive") }), sel);

      const curRot = rotateDays();
      const curRotStr = curRot === null ? "" : String(curRot);
      const rotOpts = [el("option", { value: "", text: t("adr.rot.off"), selected: curRot === null ? true : null })]
        .concat(rotateChoices(curRot).map((d) => el("option", { value: String(d), text: t("adr.rot.every", { n: d }), selected: curRot === d ? true : null })));
      const rotSel = el("select", { class: "gx-input kk-adr-bar__sel kk-adr-bar__sel--rot", "aria-label": t("adr.rot.lbl"), title: t("adr.rot.hint"), "data-adr-rotate-sel": "" }, rotOpts);
      rotSel.value = curRotStr;
      rotSel.addEventListener("change", () => {
        if (S.busy) { rotSel.value = curRotStr; return; }
        const nextVal = rotSel.value === "" ? null : Number(rotSel.value);
        if (nextVal === curRot) return;
        setRotate(nextVal, () => { rotSel.value = curRotStr; }).then((ok) => { if (!ok) rotSel.value = curRotStr; });
      });
      rotCtrl = el("div", { class: "kk-adr-bar__rot" },
        el("span", { class: "kk-adr-bar__lbl", text: t("adr.rot.lbl") }), rotSel);
    }
    if (g || (S.doc && S.doc.drop_dark !== undefined)) {
      const ddOn = dropDarkOn();
      const ddBtn = el("button", {
        type: "button",
        class: "gx-sw kk-adr-bar__drop",
        role: "switch",
        "aria-checked": String(ddOn),
        "aria-label": t("adr.dropDark"),
        title: t("adr.dropDarkH"),
        "data-adr-drop-dark": "",
      }, el("span", { class: "kk-adr-bar__lbl", text: t("adr.dropDark") }), el("span", { class: "gx-track" }));
      ddBtn.addEventListener("click", () => { if (!S.busy) setDropDark(!ddOn); });
      dropCtrl = ddBtn;
    }
    const colsBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary kk-adr-cols__btn",
      "aria-haspopup": "dialog",
      "aria-expanded": String(!!S.colsOpen),
      "data-adr-cols-btn": "",
    }, el("span", { text: t("adr.colsBtn") }), K.icon("chevron-down", 14));
    colsBtn.addEventListener("click", () => toggleColsPop());
    const pop = S.colsOpen ? el("div", { class: "kk-adr-cols__pop", role: "dialog", "aria-label": t("adr.colsAria") },
      K.apeButton ? K.apeButton("addresses", true) : null,
      COL_DEFS.map((c) => {
        const key = c[0], on = !!S.cols[key];
        const opt = el("button", { type: "button", class: "kk-adr-cols__opt", role: "checkbox", "aria-checked": String(on), "data-adr-col-opt": key },
          el("span", { class: "kk-adr-cols__ck" }, on ? K.icon("check", 14) : null),
          el("span", { text: t(c[2]) }));
        opt.addEventListener("click", () => { S.cols[key] = !S.cols[key]; paint(); });
        return opt;
      })) : null;
    const colsWrap = el("div", { class: "kk-adr-cols" }, colsBtn, pop);
    return el("div", { class: "kk-adr-bar" }, seg, el("div", { class: "kk-adr-bar__end" }, modeCtrl, rotCtrl, dropCtrl, colsWrap));
  }
  function swCell(on, gd, aria, attrName, ip, onClick, showLock) {
    const sw = el("button", {
      type: "button",
      class: "gx-sw kk-adr-sw",
      role: "switch",
      "aria-checked": String(!!on),
      "aria-disabled": gd.locked ? "true" : "false",
      "aria-label": aria,
      title: gd.locked && gd.msg ? gd.msg : null,
      [attrName]: ip,
    }, el("span", { class: "gx-track" }));
    sw.addEventListener("click", onClick);
    return el("div", { class: "kk-adr-tbl__swcell" },
      sw,
      showLock ? el("span", { class: "kk-adr-sw__lock", title: gd.msg || null }, K.icon("lock", 14)) : null);
  }
  function rowEl(r, solo) {
    if (solo) return el("div", { class: "kk-adr-r kk-adr-r--solo" + (gone(r) ? " is-gone" : ""), role: "listitem" }, detBlock(r));
    const open = S.open === r.ip, v6 = isV6(r.ip), ic = inCode(r);
    const listenOn = !gone(r) && ic !== "off";
    const giveOn = !gone(r) && ic === "accept_give";
    const outOn = egressOn(r);
    const lg = listenGuard(r), gg = giveGuard(r), eg = egressGuard(r);
    const addrBtn = el("button", { type: "button", class: "kk-adr-tbl__addr kk-adr-r__b", "aria-expanded": String(open), "data-adr-row": r.ip },
      el("span", { class: dotCls(r) }),
      numB(r.n),
      el("span", { class: "kk-adr-r__ip", text: r.ip, title: r.ip }),
      el("span", { class: "kk-adr-r__ch" }, K.icon("chevron-down", 16)));
    addrBtn.addEventListener("click", () => openRow(open ? "" : r.ip, false));
    const ifTxt = ifaceText(r);
    const ifChip = ifTxt && ifTxt !== "—" ? el("span", { class: TAG + " kk-adr-tbl__iface", text: ifTxt }) : null;
    const lfChip = v6 && !has(r, "deprecated") && !has(r, "dynamic") ? el("span", { class: TAG, text: t("adr.life.static") }) : null;
    const dark = isRowDark(r);
    const firstCell = dark && !S.cols.tags
      ? el("div", { class: "kk-adr-tbl__addrcell" }, addrBtn, chip({ cls: TW, t: t("adr.tag.dark"), full: t("adr.full.dark") }), backDarkBtn(r, "data-adr-back"))
      : addrBtn;
    const cells = [firstCell];
    if (S.cols.tags) cells.push(el("div", { class: "kk-adr-tbl__tags kk-adr-r__tg" }, ifChip, lfChip, tags(r).map(chip), dark ? backDarkBtn(r, "data-adr-back") : null));
    if (S.cols.users) cells.push(el("span", { class: "kk-adr-tbl__users kk-mip-ru", text: usersShort(r) }));
    if (S.cols.listen) cells.push(swCell(listenOn, lg, t("adr.sw.listenAria", { ip: r.ip }), "data-adr-sw-listen", r.ip, () => onToggleListen(r), listenOn && lg.locked));
    if (S.cols.give) cells.push(swCell(giveOn, gg, t("adr.sw.giveAria", { ip: r.ip }), "data-adr-sw-give", r.ip, () => onToggleGive(r), giveOn && gg.locked));
    if (S.cols.out) cells.push(swCell(outOn, eg, t("adr.sw.egressAria", { ip: r.ip }), "data-adr-sw-out", r.ip, () => onToggleEgress(r), false));
    if (open) cells.push(detBlock(r));
    return el("div", { class: "kk-adr-tbl__row" + (gone(r) ? " is-gone" : ic === "off" ? " is-off" : ""), role: "listitem" }, cells);
  }
  // нет IPv6: «выключен в ядре» (ipv6_off ядра) или «на сервере нет» — кадры С3 и С2
  const noV6 = () => el("p", { class: "kk-adr-list__e", "data-adr-e": doc() && doc().ipv6_off === true ? "off" : "none", text: t(doc() && doc().ipv6_off === true ? "adr.v6off" : "adr.noV6") });
  function v6warn() { const v6 = rows6().filter((r) => !gone(r)); return v6.length && v6.every((r) => has(r, "no_route6")) ? t("adr.warn.noRoute6") : ""; }
  function listBlock() {
    const v4All = rows4(), v6All = rows6(), w = v6warn();
    const v4 = v4All.filter(matchFilter), v6 = v6All.filter(matchFilter);
    const activeCols = COL_DEFS.filter((c) => S.cols[c[0]]);
    const colSig = activeCols.length ? activeCols.map((c) => c[1]).join("-") : "none";
    const headCells = [el("span", { text: t("adr.col.addr") })]
      .concat(activeCols.map((c) => el("span", { class: c[0] === "tags" ? null : "is-center", text: t(c[2]) })));
    const head = el("div", { class: "kk-adr-tbl__h", "aria-hidden": "true" }, headCells);
    const g = (h, warn) => el("div", { class: "kk-adr-tbl__g" }, el("span", { text: h }), warn ? el("span", { class: "kk-adr-warn", text: warn }) : null);
    const body = [head];
    const showV4 = S.filter !== "v6";
    const showV6 = S.filter !== "v4";
    if (showV4 && v4.length) {
      body.push(g(t("adr.gV4", { n: v4.length })));
      v4.forEach((r) => body.push(rowEl(r)));
    }
    if (showV6) {
      if (v6.length) {
        body.push(g(t("adr.gV6", { n: v6.length }), w));
        v6.forEach((r) => body.push(rowEl(r)));
      } else if (S.filter === "all" || S.filter === "v6") {
        body.push(g(t("adr.gV6none"), w));
        body.push(noV6());
      }
    }
    if (!v4.length && !v6.length && S.filter !== "all" && !(S.filter === "v6" && !v6All.length)) {
      body.push(el("p", { class: "kk-adr-tbl__empty", text: t("adr.fltEmpty") }));
    }
    return el("div", { class: "kk-adr-tbl-wrap" },
      el("div", { class: "kk-adr-tbl kk-mip-list", "data-cols": colSig, role: "list" }, body));
  }
  // телефон: группы строк gx-mrow; нажатие — адрес во весь экран
  function phoneList() {
    const Kit = K.Kit, w = v6warn();
    const sec = (h, rows, warn, empty) => el("div", { class: "gx-msec" }, el("div", { class: "gx-msec__h" }, el("h3", { class: "gx-msec__t", text: h })),
      warn ? why("triangle-exclamation", warn) : null,
      rows.length ? Kit.mlist(rows.map((r) => Kit.mrow({ lead: el("span", { class: dotCls(r) }), title: r.ip, mono: true, aria: r.ip,
        sub: [r.n ? t("adr.num", { n: r.n }) : t("adr.nNone")].concat(tags(r).map((x) => x.t), [t("adr.outL") + " " + outShort(r)]).join(" · "), end: inShort(r), find: null,
        onClick: () => showDet(r.ip) }))) : empty);
    return [sec(t("adr.gV4", { n: rows4().length }), rows4(), "", null), sec(rows6().length ? t("adr.gV6", { n: rows6().length }) : t("adr.gV6none"), rows6(), w, noV6())];
  }
  function phoneDetail(r) {
    const Kit = K.Kit, v6 = isV6(r.ip), A = v6 ? a6(r.ip) : a4(r.ip);
    const from = v6 ? t(A.dynamic || has(r, "dynamic") ? "adr.from.slaac" : "adr.from.static") : A.origin === "nat" ? t("adr.from.nat", { ip: A.local || "?" }) : A.origin === "manual" ? t("adr.from.manual") : A.origin === "host" ? t("adr.from.host") : t("adr.from.iface");
    const tone = gone(r) ? "bad" : inCode(r) === "off" ? "" : has(r, "no_route6") || has(r, "deprecated") || has(r, "echo_other") ? "warn" : "ok";
    const hero = Kit.mhero({ lead: el("span", { class: "gx-mhero__ic" + (tone ? " gx-mhero__ic--" + tone : "") }, K.icon("server", 24)), name: r.ip,
      sub: [el("span", { text: t("adr.det.sub", { iface: ifaceText(r), fam: v6 ? "IPv6" : "IPv4", from }) })] });
    const tg = tags(r);
    const nav = Kit.mnav({ back: t("adr.back"), onBack: () => showDet("") });
    if (K.apeButton) nav.querySelector(".gx-mnav__end").append(K.apeButton("addresses", true));
    return [nav, hero,
      tg.length ? el("div", { class: "gx-mchips" }, tg.map(chip)) : null,
      el("section", { class: "gx-card", id: "stAdr", "aria-label": r.ip }, el("div", { class: "kk-adr-list", role: "list" }, rowEl(r, true)))];
  }

  // ── низ блока «Адреса» ───────────────────────────────────────────────────────────────────────────────────────────
  function agoText() {
    const at = S.doc && S.doc.checked_at ? Date.parse(S.doc.checked_at) : NaN;
    if (!isFinite(at)) return t("adr.checkedNever");
    const m = Math.max(0, Math.floor((Date.now() - at) / 60000));
    return t("adr.checked", { ago: m < 1 ? t("adr.ago.now") : m < 60 ? t("adr.ago.min", { n: m }) : t("adr.ago.h", { n: Math.floor(m / 60) }) });
  }
  function summaryStrip() {
    const v4 = rows4().filter((r) => !gone(r)), v6 = rows6().filter((r) => !gone(r));
    const target = gHost().host || gHost().ip || primary() || (v4[0] && v4[0].ip) || "—";
    const chipEl = (lbl, val, mono) => el("span", { class: "kk-adr-sum__i" },
      el("span", { class: "kk-adr-sum__k", text: lbl }),
      el("b", { class: "kk-adr-sum__v" + (mono ? " kk-adr-sum__v--mono" : ""), text: val }));
    return el("div", { class: "kk-adr-sum" },
      chipEl("IPv4", String(v4.length), false),
      chipEl("IPv6", String(v6.length), false),
      chipEl(t("adr.bGive"), target, true));
  }
  function footBlock() {
    const chk = U.btn(t("adr.check"), "tertiary", () => reload(true), { icon: "arrow-rotate-right", tip: t("adr.checkedH") });
    chk.dataset.adrCheck = "";
    const rs = U.btn(t("adr.reset"), "tertiary", () => resetRoles(), { tip: t("adr.resetH") });
    rs.dataset.adrReset = "";
    return el("div", { class: "kk-adr-foot" }, chk, el("span", { class: "kk-adr-foot__t", text: agoText() }),
      el("span", { class: "kk-adr-foot__sp" }), rs);
  }

  // ── «Выдача» (3.3.7.17, кадры А2) ───────────────────────────────────────────────────────────────────────────────────
  // «Пользователи по адресам» — одна полоса долями (CSSOM flex), легенда — значок, номер, адрес, без чисел (числа — в
  // списке «Адресов», D-3317-mip-r1, решение 1); адрес для клиентов — домен: имя и «A → адрес» (одна строка из A-записи)
  const SEGN = (i) => "kk-mip-ub__s kk-mip-ub__s--" + ((i % 4) + 1);
  function gLabel(x) {
    if (x.ip) return [el("span", { class: "kk-mip-ub__ip", text: x.ip })];
    const one = rows4().filter(dnsRow);
    return [el("span", { class: "kk-mip-ub__ip", text: gHost().host || "—" }), one.length === 1 ? el("span", { class: "kk-mip-ub__dom", text: t("adr.dom", { ip: one[0].ip }) }) : null];
  }
  function ubar(list, cap, hint) {
    const bar = el("div", { class: "kk-mip-ub__bar", role: "img", "aria-label": cap + ": " + list.map((x) => (x.n ? t("adr.num", { n: x.n }) : t("adr.nNone")) + " — " + (Number(x.users) || 0)).join(", ") },
      list.map((x, i) => { const s = el("i", { class: SEGN(i) }); s.style.flex = (Number(x.users) || 0) + " 1 0"; return s; }));
    const lg = el("div", { class: "kk-mip-ub__lg" }, list.map((x, i) => el("span", { class: "kk-mip-ub__li" }, el("i", { class: SEGN(i) }), numB(x.n), gLabel(x))));
    return el("div", { class: "kk-mip-ub" }, el("p", { class: "kk-adr-cap", text: cap }), bar, lg, hint ? el("span", { class: "gx-hint", text: hint }) : null);
  }
  // «Как раздавать»: gx-radio в три колонки (часть < 820 — столбиком); «· по умолчанию» у микса, пока режим не выбран
  function modesEl(g) {
    return el("div", { class: "kk-adr-f" }, el("span", { class: "kk-adr-f__l", text: t("adr.how") }),
      el("div", { class: "gx-radio kk-mip-modes", role: "radiogroup", "aria-label": t("adr.how") }, MODES.map((m) => {
        const b = el("button", { type: "button", class: "gx-radio__i", role: "radio", "aria-checked": String(m[0] === g.mode), "data-adr-mode": m[0] },
          el("span", { class: "gx-radio__o" }), el("span", { class: "gx-radio__b" }, el("span", { class: "gx-radio__t" }, t(m[1]),
            m[0] === "mix" && g.mode_src !== "own" ? el("span", { class: "gx-opt", text: " · " + t("adr.def") }) : null), el("span", { class: "gx-radio__d", text: t(m[2]) })));
        b.addEventListener("click", () => { if (m[0] === g.mode || S.busy) return; setMode(m); });
        return b;
      })));
  }
  // «Строки IPv6» сервера: у всех · только где включено (уровни — «как выше / да / нет»); «сейчас — по умолчанию» (Р-6)
  function v6El(g) {
    const seg = el("div", { class: "gx-seg", role: "group", "aria-label": t("adr.v6rows") }, [["on", "adr.v6.on"], ["off", "adr.v6.off"]].map((o) => {
      const b = el("button", { type: "button", "aria-pressed": String(o[0] === g.v6), "data-adr-v6": o[0] }, t(o[1]));
      b.addEventListener("click", () => { if (o[0] === g.v6 || S.busy) return; setV6(o[0], t(o[1])); });
      return b;
    }));
    return el("div", { class: "kk-adr-f" }, el("span", { class: "kk-adr-f__l", text: t("adr.v6rows") }), seg,
      el("span", { class: "gx-hint", text: (g.v6_src === "auto" ? t("adr.v6.now") + " · " : "") + t("adr.v6D") }));
  }
  // «Кто какой адрес берёт» (ТЗ §3.8): у протокола две дорожки — IPv4 по выдаче · строка IPv6 (не выдаётся IPv6 — серая)
  function plBlock(six) {
    return [el("p", { class: "kk-adr-cap", text: t("adr.pl.cap") }), el("div", { class: "kk-adr-pl kk-mip-pl" }, PL.map((p) => el("div", { class: "kk-adr-pl__i" + (p[1] ? "" : " is-na") },
      el("span", { class: "kk-mip-pl__x" }, el("i", { class: X(p[1] ? "on" : "") }), el("i", { class: X(p[2] ? (six ? "on" : "") : "na") })),
      el("span", { class: "kk-adr-pl__n", text: p[0] }), el("span", { class: "kk-adr-pl__s", text: t(p[1] ? "adr.pl.v4" : "adr.pl.host") + " · " + t(p[2] ? "adr.pl.v6" : "adr.pl.no6") })))),
    why("circle-info", t("adr.pl.cert")), why("circle-info", t("adr.pl.ovpn"))];
  }
  // «Забрали новое» (give.seen — Б, Ш4; нет — блока нет): fresh из total полосой, до 5 «не обновлялись N дней»
  function seenBlock(s) {
    const tot = isObj(s) ? Number(s.total) || 0 : 0;
    if (!tot) return null;
    const fresh = Math.max(0, Math.min(tot, Number(s.fresh) || 0)), bar = el("i", { class: SEGN(0) });
    bar.style.width = Math.round(fresh / tot * 100) + "%";
    const stale = arr(s.stale).filter(isObj).slice(0, 5);
    return el("div", { class: "kk-mip-seen" }, el("div", { class: "kk-mip-seen__h" }, el("span", { class: "kk-adr-f__l", text: t("adr.seen") }),
      el("span", { class: "kk-mip-seen__n" }, el("b", { text: String(fresh) }), " " + t("adr.of", { n: tot }))),
      el("div", { class: "kk-mip-ub__bar", role: "img", "aria-label": t("adr.seen") + ": " + fresh + " " + t("adr.of", { n: tot }) }, bar), el("span", { class: "gx-hint", text: t("adr.seenH") }),
      stale.length ? el("ul", { class: "kk-mip-seen__l" }, stale.map((x) => el("li", {}, el("span", { class: "kk-mip-seen__w", text: nameOf(x) }),
        el("span", { class: "kk-mip-seen__d", text: t("adr.stale", { d: K.tn("adr.days", Number(x.days) || 0) }) })))) : null);
  }
  // общие предупреждения выдачи (give.warn) — одной полосой сверху блока, в строках не повторяются
  const giveWarns = (g) => arr(g.warn).map((c) => (c === "dns_unknown" ? t("adr.warn.dns_unknown", { dom: gHost().host || "—" }) : c === "same64" ? t("adr.warn.same64") : "")).filter(Boolean);
  // Ш11–Ш13: сводка «Подписки по адресам» (вне легенды полосы kk-mip-ub__lg)
  function subPreviewBlock(g, v4, v6) {
    if (!v4.length && !v6.length) return null;
    const tot = v4.reduce((s, x) => s + (Number(x.users) || 0), 0);
    const kv = [];
    v4.forEach((x) => {
      const addr = x.ip || gHost().host || "—";
      const k = (x.n ? t("adr.num", { n: x.n }) : t("adr.nNone")) + " · " + addr;
      const n = Number(x.users) || 0;
      const pct = tot > 0 ? Math.round(n * 100 / tot) : 0;
      const v = g.mode === "all" ? t("adr.subPrev.allRow", { n: v4.length })
        : g.mode === "one" ? t("adr.subPrev.oneRow", { n })
        : t("adr.subPrev.mixRow", { n, pct });
      kv.push({ k, v, s: x.pinned > 0 ? t("adr.subPrev.pin", { n: x.pinned }) : "" });
    });
    v6.forEach((x) => {
      const k = (x.n ? t("adr.num", { n: x.n }) : t("adr.nNone")) + " · " + (x.ip || "—");
      const v = g.v6 === "on" ? t("adr.subPrev.v6All") : t("adr.subPrev.v6Opt");
      kv.push({ k, v, s: x.pinned > 0 ? t("adr.subPrev.pin", { n: x.pinned }) : "" });
    });
    return el("div", { class: "kk-adr-f", "data-adr-sub-prev": "" },
      el("p", { class: "kk-adr-cap", text: t("adr.subPrev.cap") }), kvEl(kv));
  }
  // Ш11–Ш13: живая подсказка о состоянии IPv6-входа
  function v6EntryHintBlock(g, v6) {
    const mode = g.v6 === "on" ? t("adr.v6.on") : t("adr.v6.off");
    if (v6.length) {
      const ip = String(v6[0].ip || "");
      const row = rows6().find((r) => r.ip === ip) || null;
      const dyn = !!(a6(ip).dynamic || (row && has(row, "dynamic")));
      return why(dyn ? "triangle-exclamation" : "circle-info",
        dyn ? t("adr.v6Entry.readyDyn", { ip, mode }) : t("adr.v6Entry.readyStatic", { ip, mode }));
    }
    const r6 = rows6(), live6 = r6.filter((r) => !gone(r));
    if (r6.length) {
      if (live6.length && live6.every((r) => has(r, "no_route6"))) return why("triangle-exclamation", t("adr.v6Entry.noRoute"));
      const g6 = give6();
      if (g6.ip && g6.why) return why("triangle-exclamation", t("adr.v6Entry.blocked", { ip: g6.ip, why: t(WHY[g6.why] || "adr.give.why.off") }));
      return why("circle-info", t("adr.v6Entry.avail", { n: live6.length || r6.length }));
    }
    if (doc() && doc().ipv6_off === true) return why("circle-info", t("adr.v6Entry.kernelOff"));
    return why("circle-info", t("adr.v6Entry.none"));
  }
  function rotateFieldEl() {
    const curRot = rotateDays();
    const curRotStr = curRot === null ? "" : String(curRot);
    const opts = [el("option", { value: "", text: t("adr.rot.off"), selected: curRot === null ? true : null })]
      .concat(rotateChoices(curRot).map((d) => el("option", { value: String(d), text: t("adr.rot.every", { n: d }), selected: curRot === d ? true : null })));
    const sel = el("select", { class: "gx-input kk-adr-rot-sel", "aria-label": t("adr.rot.lbl"), "data-adr-give-rotate": "" }, opts);
    sel.value = curRotStr;
    sel.addEventListener("change", () => {
      if (S.busy) { sel.value = curRotStr; return; }
      const nextVal = sel.value === "" ? null : Number(sel.value);
      if (nextVal === curRot) return;
      setRotate(nextVal, () => { sel.value = curRotStr; }).then((ok) => { if (!ok) sel.value = curRotStr; });
    });
    return el("div", { class: "kk-adr-f" }, el("span", { class: "kk-adr-f__l", text: t("adr.rot.lbl") }), sel,
      el("span", { class: "gx-hint", text: t("adr.rot.hint") }));
  }
  function dropDarkFieldEl() {
    const on = dropDarkOn();
    const sw = el("button", { type: "button", class: "gx-sw", role: "switch", "aria-checked": String(on), "data-adr-give-drop-dark": "" },
      el("span", { class: "gx-sw__t" }, el("span", { text: t("adr.dropDark") }), el("span", { text: t("adr.dropDarkH") })),
      el("span", { class: "gx-track" }));
    sw.addEventListener("click", () => { if (!S.busy) setDropDark(!on); });
    return el("div", { class: "kk-adr-f" }, sw);
  }
  function giveBlock() {
    const g = G();
    if (!g) return null;
    const v4 = gItems().filter((x) => x.fam === 4 && acts(x)), v6 = gItems().filter((x) => x.fam === 6 && acts(x)), six = rows6().length > 0;
    const card = (body) => el("section", { class: "gx-card", id: "stAdrGive", "aria-label": t("adr.bGive") }, cardHead(t("adr.bGive")), body);
    // один выдаваемый адрес (А2·один): компактная плашка без перегруза мелким шрифтом
    if (v4.length <= 1 && !v6.length) {
      const h = v4[0] || {};
      return card(el("div", { class: "kk-adr-give" },
        el("div", { class: "kk-mip-one", title: t("adr.one2H") },
          el("span", { class: "kk-mip-one__t", text: t("adr.one2") }),
          el("b", { class: "kk-mip-one__ip", text: h.ip || gHost().host || gHost().ip || "—" })),
        v6EntryHintBlock(g, v6)));
    }
    const ws = giveWarns(g);
    return card(el("div", { class: "kk-adr-give kk-mip-give" }, ws.length ? U.al("warning", "", ws.join(" ")) : null,
      ubar(v4, t("adr.ub.cap"), g.mode === "all" ? t("adr.ub.all", { n: v4.length }) : ""), v6.length ? ubar(v6, t("adr.ub.v6"), "") : null,
      modesEl(g), rotateFieldEl(), dropDarkFieldEl(), six ? v6El(g) : null, plBlock(v6.length > 0), seenBlock(g.seen),
      subPreviewBlock(g, v4, v6), v6EntryHintBlock(g, v6),
      six ? why("circle-info", t("adr.gName")) : null, six ? why("arrow-rotate-right", t("adr.gXray")) : null));
  }
  // q07: VLESS Reality uTLS fingerprint + ALPN selector (GET|PUT /api/gw/inbounds/vless/settings)
  function vlessApi() {
    if (typeof K.req === "function") return {
      get: () => K.req("GET", "/api/gw/inbounds/vless/settings"),
      put: (b) => K.req("PUT", "/api/gw/inbounds/vless/settings", b),
    };
    const ib = K.API && K.API.inbounds;
    if (ib && typeof ib.settings === "function" && typeof ib.setPut === "function") return {
      get: () => ib.settings("vless"),
      put: (b) => ib.setPut("vless", b),
    };
    return null;
  }
  function loadVless() {
    const api = vlessApi();
    if (!api) return Promise.resolve(false);
    const mine = ++S.vless.seq;
    return api.get().then((d) => {
      if (mine !== S.vless.seq) return false;
      if (!isObj(d) || (!d.fp && !Array.isArray(d.fp_choices))) { S.vless.absent = true; return false; }
      S.vless.doc = d;
      S.vless.fp = String(d.fp || "chrome");
      S.vless.alpn = String(d.alpn || "http/1.1");
      S.vless.absent = false;
      paint();
      return true;
    }, (e) => {
      if (mine !== S.vless.seq) return false;
      if (e && (e.status === 404 || e.status === 409)) { S.vless.absent = true; S.vless.doc = null; paint(); }
      return false;
    });
  }
  function saveVless() {
    const api = vlessApi(), V = S.vless;
    if (!api || !V.doc || V.busy) return Promise.resolve(false);
    const fp = V.fp || String(V.doc.fp || "chrome");
    const alpn = V.alpn || String(V.doc.alpn || "http/1.1");
    if (fp === String(V.doc.fp || "chrome") && alpn === String(V.doc.alpn || "http/1.1")) return Promise.resolve(false);
    V.busy = true;
    paint();
    const send = (yes) => {
      const body = { fp, alpn, ver: V.doc.ver };
      if (yes) body.yes = true;
      return api.put(body);
    };
    const done = (res) => {
      V.busy = false;
      if (isObj(res)) {
        V.doc = Object.assign({}, V.doc, {
          fp: res.fp || fp,
          alpn: res.alpn || alpn,
          ver: res.ver || V.doc.ver,
        });
        V.fp = String(V.doc.fp);
        V.alpn = String(V.doc.alpn);
      }
      const warns = [].concat(arr(res && res.warnings), arr(res && res.apply && res.apply.warnings)).filter((x) => typeof x === "string" && x);
      K.toast((res && res.text) || t("adr.vless.saved"), warns.join(" "), warns.length ? "warning" : "success");
      paint();
      loadVless();
      return true;
    };
    const fail = (e) => {
      V.busy = false;
      if (e && e.status === 409 && e.code === "object_changed") {
        K.toast(t("adr.vless.changed"), "", "warning");
        paint();
        return loadVless().then(() => false);
      }
      if (e && e.status === 409 && e.data && (e.data.need === "confirm" || e.data.need === "yes")) {
        paint();
        const cons = arr(e.data.consequences).length ? arr(e.data.consequences) : (e.message ? [e.message] : []);
        return ask({ title: t("adr.vless.dlgTitle"), btn: t("adr.vless.save"), tone: "accent", icon: "arrow-rotate-right", q: false }, cons, e.data).then((yes) => {
          if (!yes) return false;
          V.busy = true;
          paint();
          return send(true).then(done, (e2) => { V.busy = false; paint(); K.toast((e2 && e2.message) || t("adr.errT"), "", "danger"); return false; });
        });
      }
      paint();
      K.toast((e && e.message) || t("adr.errT"), "", "danger");
      return false;
    };
    return send(false).then(done, fail);
  }
  function vlessTlsCard() {
    const V = S.vless;
    if (!V.doc || V.absent) return null;
    const fps = arr(V.doc.fp_choices).length ? arr(V.doc.fp_choices).map(String) : VLESS_FPS;
    const alpns = arr(V.doc.alpn_choices).length ? arr(V.doc.alpn_choices).map(String) : VLESS_ALPNS;
    const curFp = V.fp || String(V.doc.fp || "chrome");
    const curAlpn = V.alpn || String(V.doc.alpn || "http/1.1");
    const fpLabel = (v) => (v === "random" ? t("adr.vless.fpRandom") : FP_LABELS[v] || v);
    const makeSel = (label, cur, opts, key, onChg) => {
      const s = el("select", { class: "gx-input", "aria-label": label, disabled: V.busy ? true : null });
      s.setAttribute(key, "");
      const all = opts.slice();
      if (cur && !all.some((o) => o[0] === cur)) all.push([cur, cur]);
      all.forEach((o) => s.append(el("option", { value: o[0], text: o[1], selected: o[0] === cur ? true : null })));
      s.value = cur;
      s.addEventListener("change", () => { onChg(s.value); paint(); });
      return s;
    };
    const fpSel = makeSel(t("adr.vless.fp"), curFp, fps.map((v) => [v, fpLabel(v)]), "data-adr-vless-fp", (v) => { V.fp = v; });
    fpSel.title = t("adr.vless.fpH");
    const alpnSel = makeSel(t("adr.vless.alpn"), curAlpn, alpns.map((v) => [v, v]), "data-adr-vless-alpn", (v) => { V.alpn = v; });
    alpnSel.title = t("adr.vless.alpnH");
    const dirty = curFp !== String(V.doc.fp || "chrome") || curAlpn !== String(V.doc.alpn || "http/1.1");
    const rnd = arr(V.doc.fp_random).length ? arr(V.doc.fp_random).map(String) : VLESS_FP_RND;
    const fpWarn = rnd.indexOf(curFp) >= 0 ? U.al("warning", "", t("adr.vless.fpRandomW")) : null;
    if (fpWarn) fpWarn.setAttribute("data-adr-vless-fpwarn", "");
    const saveBtn = U.btn(t("adr.vless.save"), "primary", () => saveVless(), { disabled: !dirty || V.busy, tip: t("adr.vless.reissueH") });
    saveBtn.dataset.adrVlessSave = "";
    return el("section", { class: "gx-card kk-adr-vless", id: "stAdrVless", "aria-label": t("adr.vless.title") },
      cardHead(t("adr.vless.title")),
      kvEl([
        { k: t("adr.vless.fp"), sel: fpSel },
        { k: t("adr.vless.alpn"), sel: alpnSel },
      ]),
      fpWarn,
      el("div", { class: "kk-adr-acts kk-adr-acts--end" },
        el("span", { class: "gx-hint", text: t("adr.vless.reissueH") }),
        saveBtn));
  }

  // ── «Выход» ──────────────────────────────────────────────────────────────────────────────────────────────────────
  // узлы выходов справа в схеме: все, если входят в room строк, иначе room − 1 (последняя строка — «ещё N»). В «ещё N»
  // уходят выходы с адреса маршрута prim (его линии и так есть — «Напрямую», «Сервер»), а не единственные у своего узла
  // слева — иначе узел остаётся без линии (выход по IPv6 — «маршрут IPv6», выход со своего адреса)
  function schPick(nodes, prim, room) {
    if (nodes.length <= room) return nodes.slice();
    const own = [];
    nodes.forEach((n) => { if (n.from !== prim && !own.some((o) => o.from === n.from)) own.push(n); });
    return own.concat(nodes.filter((n) => own.indexOf(n) < 0 && n.from !== prim), nodes.filter((n) => own.indexOf(n) < 0 && n.from === prim)).slice(0, room - 1);
  }
  function outBlock() {
    const prim = primary(), dIp = directIp(), dOn = directOn(), ex = exRows();
    const v4ex = ex.filter((x) => !isV6(x.host)), v6ex = ex.filter((x) => isV6(x.host));
    const route6 = (rows6().find((r) => !gone(r) && a6(r.ip).route_ok6 === true) || {}).ip || "";
    // левые узлы: адрес маршрута, адреса, с которых что-то идёт, маршрут IPv6 (есть выходы по IPv6)
    const left = [{ ip: prim, s: t("adr.sch.route") }];
    const fromIp = (ip) => { if (ip && ip !== prim && !left.some((n) => n.ip === ip)) left.push({ ip, s: t("adr.sch.out") }); };
    if (dOn) fromIp(dIp);
    v4ex.forEach((x) => { const s = srcOf(x.id); if (s !== "main") fromIp(s); });
    if (v6ex.length && route6) left.push({ ip: route6, s: t("adr.sch.route6"), v6: true });
    // правые: «Напрямую», выходы (не больше SCH_MAX − 2, остальные — «ещё N»), сервер
    const right = [{ b: t("adr.sch.direct"), s: t("adr.sch.all"), from: dOn && dIp ? dIp : prim, cur: true }];
    const exNodes = v4ex.map((x) => { const s = srcOf(x.id); return { b: exTitle(x), s: s === "main" ? t("adr.oByRoute") : t("adr.sch.from", { ip: s }), from: s === "main" ? prim : s }; })
      .concat(v6ex.map((x) => ({ b: exTitle(x), s: t("adr.sch.v6"), from: route6, v6: true })));
    const room = SCH_MAX - 2;
    schPick(exNodes, prim, room).forEach((n) => right.push(n));
    if (exNodes.length > room) { const n = exNodes.length - room + 1; right.push({ b: t("adr.sch.more", { n }), s: K.tn("adr.sch.moreS", n), from: "" }); }
    right.push({ b: t("adr.sch.srv"), s: t("adr.oOwnS"), from: prim });
    const H = SCH_ROW * right.length;
    const ly = left.map((n, j) => Math.round(H * (j + 0.5) / left.length));
    const lEl = el("div", { class: "kk-adr-sch__l" }, left.map((n, j) => { const s = el("span", { class: "kk-adr-sch__n" }, el("span", { class: "kk-adr-sch__ip", text: n.ip || "—", title: n.ip || null }), el("span", { class: "kk-adr-sch__s", text: n.s })); s.style.top = ly[j] + "px"; return s; }));
    lEl.style.height = H + "px";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "kk-adr-sch__svg"); svg.setAttribute("viewBox", "0 0 100 " + H); svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("aria-hidden", "true");
    svg.style.height = H + "px";
    right.forEach((n, i) => {
      const j = left.findIndex((x) => x.ip === n.from);
      if (j < 0) return;
      const y1 = ly[j], y2 = SCH_ROW * i + SCH_ROW / 2, p = document.createElementNS(NS, "path");
      p.setAttribute("d", "M0 " + y1 + " C50 " + y1 + " 50 " + y2 + " 100 " + y2);
      if (n.cur) p.setAttribute("class", "is-cur"); else if (n.v6) p.setAttribute("class", "is-v6");
      svg.append(p);
    });
    const rEl = el("div", { class: "kk-adr-sch__r" }, right.map((n) => el("span", { class: "kk-adr-sch__t" + (n.cur ? " is-cur" : "") }, el("b", { text: n.b, title: n.b }), el("span", { text: n.s, title: n.s }))));
    rEl.style.gridTemplateRows = "repeat(" + right.length + ", " + SCH_ROW + "px)";
    const sch = el("div", { class: "kk-adr-sch", role: "img", "aria-label": t("adr.schAria") + ": " + right.map((n) => n.b + " — " + (n.from || "")).join("; ") }, lEl, svg, rEl);
    const sees = dOn && dIp ? dIp : prim;
    const okIps = rows4().filter(outOk).map((r) => r.ip);
    const sel = (label, cur, opts, onPick, key) => {
      const s = el("select", { class: "gx-input", "aria-label": label, "data-adr-sel": key });
      const all = opts.slice();
      if (cur && !all.some((o) => o[0] === cur)) all.push([cur, cur]);
      all.forEach((o) => s.append(el("option", { value: o[0], text: o[1], selected: o[0] === cur ? true : null })));
      s.value = cur;
      s.addEventListener("change", () => { if (S.busy) { s.value = cur; return; } onPick(s.value, () => { s.value = cur; }); });
      return s;
    };
    const kv = [{ k: t("adr.oDirect"), sel: sel(t("adr.oDirect"), dIp, [["", t("adr.oDefault")]].concat(okIps.map((ip) => [ip, ip])), (v, undo) => setDirect(v || null, undo), "direct") }];
    v4ex.forEach((x) => kv.push({ k: exTitle(x), sel: sel(exTitle(x), srcOf(x.id), [["main", t("adr.oByRoute")]].concat(okIps.map((ip) => [ip, ip])), (v, undo) => setExit(x, v, undo), "exit:" + x.id) }));
    v6ex.forEach((x) => kv.push({ k: exTitle(x), v: t("adr.oV6") }));
    kv.push({ k: t("adr.oOwn"), v: t("adr.oFromRoute"), s: t("adr.oOwnS") });
    const idle = dIp && !dOn ? why("triangle-exclamation", t("adr.oIdle", { ip: dIp, why: t("adr.oWhy." + (mip().direct.why || "route")) })) : null;
    // REV-3315-b3 З-2: адрес маршрута не «для выхода», а выходы без своего адреса подключаются с него (mip.route_out)
    const ro = isObj(mip().route_out) ? mip().route_out : null;
    const loose = ro && arr(ro.ids).length ? U.al("warning", "", t("adr.routeLoose", { ip: ro.ip || prim, names: shortList(arr(ro.ids).map((id) => (ex.find((x) => x.id === id) || {}).name || id)) })) : null;
    // F12б: выходам без своего адреса — адреса «для выхода» поровну (подтверждение — последствия сервера)
    const sp = U.btn(t("adr.oSpread"), "tertiary", () => spread(), { icon: "arrow-right-arrow-left" });
    sp.dataset.adrSpread = "";
    return el("section", { class: "gx-card kk-adr-out", id: "stAdrOut", "aria-label": t("adr.bOut") }, cardHead(t("adr.bOut")), sch,
      el("p", { class: "kk-adr-sees" }, el("span", { text: t("adr.oSees") }), el("b", { text: sees || "—" }), sees === prim ? el("span", { text: t("adr.oRoute") }) : null),
      idle, loose, kvEl(kv), why("arrow-rotate-right", t("adr.oXray")), el("div", { class: "kk-adr-acts" }, sp, el("span", { class: "gx-hint", text: t("adr.oSpreadH") })));
  }

  // ── полосы над блоком ────────────────────────────────────────────────────────────────────────────────────────────
  // смена префикса IPv6: последнее событие ленты, пока на сервере есть адрес старого /64 (он устаревает) или роль на нём
  function prefixEvent() {
    const ov = K.R.overview && K.R.overview.data, list = [].concat(S.ev ? [S.ev] : [], arr(ov && ov.liveRaw && ov.liveRaw.events));
    const e = list.find((x) => isObj(x) && x.kind === "ip6_prefix_changed");
    if (!e) return null;
    const a = isObj(e.args) ? e.args : e;
    if (!a.old || !a.suggest) return null;
    const inOld = (ip) => net64(ip) === String(a.old).toLowerCase();
    const roles = arr(mip().in6 && mip().in6.list).concat(give6().ip ? [give6().ip] : []).filter(inOld);
    const live = rows6().some((r) => inOld(r.ip) && !gone(r));
    return roles.length || live ? { old: String(a.old), new: String(a.new || net64(a.suggest)), ip: String(a.suggest), roles } : null;
  }
  function topAlerts() {
    const out = [];
    if (gwOff()) out.push(U.al("warning", t("adr.gwOffT"), t("adr.gwOff")));
    // ядро П3: warnings чтения (сбой отложенного перезапуска xray — пока xray не догонит) — одной полосой, без повторов
    const ws = warnsOf(S.doc).filter((w, i, a) => a.indexOf(w) === i);
    if (ws.length) out.push(U.al("warning", "", ws.join(" ")));
    const p = prefixEvent();
    if (p) {
      const btn = p.roles.length && rows6().some((r) => r.ip === p.ip && !gone(r)) ? U.btn(t("adr.moveRole", { ip: p.ip }), "tertiary", () => moveRole(p)) : null;
      out.push(U.al("warning", t("adr.pfxT", { old: p.old, new: p.new }), t("adr.pfx", { ip: p.ip }), { btns: [btn] }));
    }
    return out;
  }
  const cardHead = (title, subFull, subShort) => el("div", { class: "gx-card__head" },
    el("div", { class: "gx-card__tt" },
      el("span", { class: "gx-card__title", text: title }),
      subFull ? el("p", { class: "kk-adr-headsub" },
        el("span", { class: "kk-adr-desc--full", text: subFull }),
        el("span", { class: "kk-adr-desc--short", text: subShort || subFull })) : null));
  function protoNoteLine() {
    const lnk = U.btn(t("adr.protoLink"), "link", () => K.goNav("inbounds", { focus: "vless" }));
    lnk.setAttribute("data-adr-proto-link", "");
    return el("div", { class: "kk-adr-proto-note" },
      K.icon("circle-info", 14),
      el("span", { class: "kk-adr-desc--full", text: t("adr.protoNote") }),
      el("span", { class: "kk-adr-desc--short", text: t("adr.protoNoteShort") }),
      lnk);
  }

  // ── отрисовка ────────────────────────────────────────────────────────────────────────────────────────────────────
  function skeleton() {
    const sk = el("div", { class: "gx-skel" }, [1, 2, 3, 4].map(() => { const r = el("div", { class: "gx-skel__r" }, [1, 2, 3, 4, 5].map(() => el("span", { class: "kk-adr-sk" }))); r.style.setProperty("--cols", "8px 130px minmax(0, 1fr) 100px 60px"); return r; }));
    return el("section", { class: "gx-card", "aria-busy": "true", "aria-label": t("adr.bAdr") }, cardHead(t("adr.bAdr")), sk);
  }
  function errorCard() {
    return el("section", { class: "gx-card", "aria-label": t("adr.bAdr") }, cardHead(t("adr.bAdr")),
      U.al("danger", t("adr.errT"), (S.err && S.err.message) || "", { row: true, btns: [U.btn(t("c.retry"), "tertiary", () => reload(false))] }));
  }
  const one = () => rows4().filter((r) => !gone(r)).length <= 1 && !rows6().length;
  function content() {
    if (!S.doc) return [S.err ? errorCard() : skeleton()];
    const phone = K.isPhone();
    const det = phone && S.det ? rows4().concat(rows6()).find((r) => r.ip === S.det) : null;
    if (phone && S.det && !det) S.det = "";
    if (det) return phoneDetail(det);
    const top = topAlerts();
    const oneHint = one() ? why("circle-info", t("adr.oneH")) : null;
    const adr = phone
      ? el("section", { class: "kk-adr-ph", id: "stAdr", "aria-label": t("adr.bAdr") }, phoneList(), oneHint, protoNoteLine(), footBlock())
      : el("section", { class: "gx-card", id: "stAdr", "aria-label": t("adr.bAdr") },
          cardHead(t("adr.bAdr"), t("adr.subFull"), t("adr.subShort")),
          toolbarBlock(),
          listBlock(),
          oneHint,
          protoNoteLine(),
          footBlock());
    const side = [], gb = one() ? null : giveBlock();
    if (gb) side.push(gb);
    if (rows4().filter((r) => !gone(r)).length >= 2) side.push(outBlock());
    return top.concat([el("div", { class: "kk-adr" }, adr, side.length ? el("div", { class: "kk-adr__side" }, side) : null)]);
  }
  // подпись колонки полосы: полный адрес, пока он входит в колонку, иначе короткий («.10», «::5») — по ширине самой
  // колонки, а не части (С2: четыре колонки на части 560 — полные адреса входят; шесть на 640 — уже нет). Ширина
  // колонки меняется с окном и шрифтом — ResizeObserver полосы
  let fitRO = null;
  function fitMap() {
    if (fitRO) { fitRO.disconnect(); fitRO = null; }
    const map = S.host && S.host.querySelector(".kk-adr-map");
    if (!map) return;
    const fit = () => {
      const cs = Array.from(map.querySelectorAll(".kk-adr-map__c"));
      cs.forEach((c) => c.classList.remove("is-short"));
      const cut = cs.map((c) => { const ip = c.querySelector(".kk-adr-map__ip"); return !!ip && ip.scrollWidth > ip.clientWidth + 1; });
      cs.forEach((c, i) => c.classList.toggle("is-short", cut[i]));
    };
    fit();
    if (typeof ResizeObserver === "function") { fitRO = new ResizeObserver(fit); fitRO.observe(map); }
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { if (map.isConnected) fit(); }, () => null);
  }
  // фокус переживает перерисовку: тот же элемент по data-adr-* (строка, колонка, выбор, переключатель)
  function focusKey() {
    const a = document.activeElement;
    if (!a || !S.host || !S.host.contains(a)) return null;
    for (const k of ["adrRow", "adrCol", "adrIn", "adrOut", "adrFilter", "adrModeSel", "adrColsBtn", "adrColOpt", "adrSwListen", "adrSwGive", "adrSwOut", "adrMode", "adrV6", "adrSel", "adrCheck", "adrReset", "adrSpread", "adrProtoLink", "adrVlessFp", "adrVlessAlpn", "adrVlessSave"]) if (a.dataset && a.dataset[k] !== undefined) return [k, a.dataset[k]];
    return null;
  }
  function paint() {
    if (!S.host) return;
    const fk = focusKey();
    S.host.replaceChildren(...content().filter(Boolean));
    fitMap();
    S.host.classList.toggle("is-det", !!S.det && K.isPhone());       // адрес во весь экран: без пояснения части
    if (fk) {
      const attr = "data-" + fk[0].replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());
      const n = Array.from(S.host.querySelectorAll("[" + attr + "]")).find((x) => x.getAttribute(attr) === fk[1]);
      if (n) n.focus();
    }
  }
  // телефон: адрес во весь экран и назад — шапка панели прячется и возвращается (phoneHead), экран — с начала; назад —
  // фокус на строку этого адреса
  function showDet(ip) {
    const was = S.det;
    S.det = ip; paint(); K.rehead();
    const m = S.host && S.host.closest(".gx-main");
    if (m) m.scrollTop = 0;
    const f = ip ? S.host.querySelector(".gx-mnav__back") : was ? Array.from(S.host.querySelectorAll("button.gx-mrow")).find((b) => b.getAttribute("aria-label") && b.getAttribute("aria-label").indexOf(was) === 0) : null;
    if (f) f.focus();
  }
  function openRow(ip, fromMap) {
    if (K.isPhone()) { if (ip) showDet(ip); return; }
    S.open = ip;
    paint();
    if (fromMap && ip) {
      const b = Array.from(S.host.querySelectorAll("[data-adr-row]")).find((x) => x.getAttribute("data-adr-row") === ip);
      if (b) { b.focus(); try { b.scrollIntoView({ block: "nearest" }); } catch (e) { /* старый браузер */ } }
    }
  }

  // ── обрыв связи (3.3.7.15 П2) ─────────────────────────────────────────────────────────────────────────────────────
  // Запись «Напрямую», «Для выхода», «Сбросить выбор», «Выдача» при VLESS Reality перезапускает xray: панель, открытая
  // через 443, теряет ответ записи или следующего чтения (ошибка сети, пустой ответ). Это не ошибка: через ~2 с одно
  // перечитывание GET /api/gw/addresses и фактическое состояние; не вышло — обычная ошибка
  const DROP_MS = 2000;
  const empty = (d) => !isObj(d) || !Object.keys(d).length;                  // api() отдаёт {} на пустое тело
  const dropped = (e) => !!e && e.status === 0 && e.code === "net";          // ApiError «нет связи»: fetch оборвался
  const dropErr = () => Object.assign(new Error(t("err.net")), { status: 0, code: "net" });
  const later = (ms) => new Promise((ok) => setTimeout(ok, ms));
  // предупреждения чтения (ядро П3: warnings GET /api/gw/addresses) — строки
  const warnsOf = (d) => arr(d && d.warnings).filter((x) => typeof x === "string" && x);

  // ── чтение ───────────────────────────────────────────────────────────────────────────────────────────────────────
  // -> true — прочитано и нарисовано; false — нет (или ответ устарел). again — повтор после обрыва уже был; keep — при
  // отказе оставить прежние данные и сказать тостом (перечитывание после потерянного ответа записи)
  function reload(refresh, again, keep) {
    const mine = ++S.seq;
    S.loading = true;
    const deps = K.loadAll(["exits", "gw"].concat(K.R.site ? ["site"] : [])).catch(() => null);
    const got = K.API.addresses.get(refresh ? { refresh: 1 } : null).then((d) => { if (empty(d)) throw dropErr(); return d; });
    return got.then((d) => deps.then(() => {
      if (mine !== S.seq) return false;
      S.doc = isObj(d) ? d : null; S.err = null; S.loading = false;
      paint(); K.refresh();
      return true;
    }), (e) => {
      if (mine !== S.seq) return false;
      if (!again && dropped(e)) return later(DROP_MS).then(() => (mine === S.seq ? reload(refresh, true, keep) : false));
      S.loading = false;
      if (S.doc && (refresh || keep)) K.toast(t("adr.errT"), (e && e.message) || "", "danger");
      else { S.doc = null; S.err = e || new Error(t("adr.errT")); }
      paint();
      return false;
    });
  }

  // ── записи ───────────────────────────────────────────────────────────────────────────────────────────────────────
  // o: {call(body) — запрос, body, title, mv: {a, ax, as, b, bx, bs}, items — строки панели, btn — подпись действия,
  // noTitle — заголовок отказа, undo — вернуть выбор (select) при отмене или отказе}
  function write(o) {
    if (S.busy || !S.doc) return Promise.resolve(false);
    S.busy = true;
    const send = (yes) => o.call(Object.assign({}, o.body, yes ? { yes: true } : {}, { ver: S.doc.ver }));
    // ответ записи потерян (обрыв, пустой ответ): запись могла пройти — «Применить» заперта, через ~2 с одно
    // перечитывание; прочитано — фактическое состояние и пояснение, нет — обычная ошибка чтения, выбор возвращается.
    // Ответ перечитывания устарел (П7, REV-3315-p256 П-1: тем временем «Проверить» начала другое чтение) — выбор не
    // возвращаем: запись могла пройти, а новое чтение само нарисует то, что на сервере
    const lost = () => later(DROP_MS).then(() => {
      const r = reload(false, true, true), mine = S.seq;            // reload взял свой номер сразу
      return r.then((ok) => {
        S.busy = false;
        if (ok) { K.toast(t("adr.lostT"), t("adr.lostD"), "info"); return true; }
        if (mine === S.seq && o.undo) o.undo();
        return false;
      });
    });
    // итог — тостом со словами сервера; предупреждения записи (warnings, apply.warnings: xray не поднялся и т. п.) — в
    // том же тосте, тоном «внимание»: запись прошла, но не всё применилось. xray_after: true (ядро П3) — перезапуск
    // xray отложен до ответа: «Применить» заперта, чтение — через ~2 с (оборвётся — свой повтор); сбой отложенного
    // перезапуска приходит в warnings чтения — полосой страницы (topAlerts), не тостом
    const done = (res) => {
      if (empty(res)) return lost();
      const after = isObj(res) && res.xray_after === true;
      if (!after) S.busy = false;
      const warns = [].concat(arr(res && res.warnings), arr(res && res.apply && res.apply.warnings)).filter((x) => typeof x === "string" && x);
      if (res && (res.text || warns.length)) K.toast(res.text || t("c.attention"), warns.join(" "), warns.length ? "warning" : o.kindOf ? o.kindOf(res) : "success");
      if (!after) return reload(false).then(() => true);
      return later(DROP_MS).then(() => reload(false)).then(() => { S.busy = false; return true; });
    };
    const fail = (e) => {
      if (dropped(e)) return lost();
      S.busy = false;
      if (o.undo) o.undo();
      if (e && e.status === 409 && e.code === "object_changed") { K.toast(t("adr.changed"), "", "warning"); return reload(false).then(() => false); }
      if (e && e.status === 409 && e.data && e.data.need === "confirm") return ask(o, arr(e.data.consequences), e.data).then((yes) => {
        if (!yes) return false;
        S.busy = true;
        return send(true).then(done, (e2) => { if (dropped(e2)) return lost(); S.busy = false; return refusal(o, e2); });
      });
      return refusal(o, e);
    };
    return send(false).then(done, fail);
  }
  function refusal(o, e) {
    if (e && e.status === 409 && e.code === "object_changed") { K.toast(t("adr.changed"), "", "warning"); return reload(false).then(() => false); }
    if (e && e.status === 409) {
      const d = K.openDialog({ stack: true, tone: "danger", icon: "lock", title: o.noTitle || t("adr.dlg.noAny"),
        blocks: [el("p", { class: "gx-desc", text: (e && e.message) || "" })] });
      d.setFoot([U.btn(t("adr.btn.close"), "tertiary", () => d.close(false))]);
      return reload(false).then(() => false);
    }
    K.toast((e && e.message) || t("adr.errT"), "", "danger");
    return Promise.resolve(false);
  }
  // окно «нужно подтверждение»: было → станет, «Что изменится» (строки панели, затем сервера — по одному), устройства на
  // адресе (409 смены роли: data.devices — с файлами колонками, подписки — строкой именами, «и ещё N»), вопрос
  function ask(o, cons, data) {
    return new Promise((resolve) => {
      const blocks = [];
      if (o.mv) {
        const n = (ip, x, s) => el("span", { class: "kk-adr-mv__n" }, el("b", { text: ip }), el("i", { class: X(x) }), el("span", { text: s }));
        blocks.push(el("div", { class: "kk-adr-mv" }, n(o.mv.a, o.mv.ax, o.mv.as), el("span", { class: "kk-adr-mv__a" }, K.icon("chevron-right", 16)), n(o.mv.b, o.mv.bx, o.mv.bs)));
      }
      const items = arr(o.items).map((x) => [x, 0]).concat(cons.map((x) => [String(x), 1]));
      if (items.length) blocks.push(el("p", { class: "kk-adr-dh", text: t("adr.impact") }), el("ul", { class: "gx-impact" }, items.map((i) =>
        el("li", { class: "gx-impact__i" + (i[1] ? " gx-impact__i--warn" : "") }, el("span", { class: "gx-impact__m" }, K.icon(i[1] ? "triangle-exclamation" : "dot", 14)), el("span", { text: i[0] })))));
      blocks.push(...devsBlock(data));
      if (o.q !== false) blocks.push(el("p", { class: "kk-adr-q", text: t("adr.q") }));
      let res = false;
      // ширина — как у gx-dlg--risk (600 px, кадры Д5–Д7): openDialog ставит --dlg-w на само окно, класс его не перебивает
      const d = K.openDialog({ stack: true, size: "600px", tone: o.tone || "warning", icon: o.icon || "triangle-exclamation", title: o.title, blocks, onClose: () => resolve(res) });
      d.box.classList.add("gx-dlg--risk");
      d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(false), { md: true }), U.btn(o.btn || t("adr.btn.go"), o.danger ? "danger" : "primary", () => { res = true; d.close(true); }, { md: true })]);
    });
  }
  // ── «Что изменится» смены роли и режима (А4, ТЗ §3.5 п. 4–5; CONTRACT-3317-give §6, §8) ────────────────────────────
  // «Пользователи по адресам» сейчас / после: сейчас — give.items[].users адресов IPv4, после — минус ушедшие, плюс
  // пришедшие по changes.addr (уникальные user.id: у пользователя без устройств переезжать нечему). -> null — никто не
  // переезжает; {N, rows: [{n, ip, b, a}]}. all — смена режима на «все списком» (REV-3317-Sh7a З-1, доска a4-mode): в
  // подписке у каждого строки всех выдаваемых IPv4 — «после» у каждого адреса все пользователи («N из N»), а не
  // changes.addr (там только переезд строки пользователя на адрес для клиентов)
  function barsOf(addr, all) {
    const at = {}, keys = [], mv = {}, seen = {};
    const key = (x) => (x.n ? "n" + x.n : "h");
    gItems().filter((x) => x.fam === 4 && acts(x) && (x.n || x.client)).forEach((x) => { const k = key(x); if (at[k]) return; at[k] = { n: x.n || null, ip: x.ip || "", b: Number(x.users) || 0 }; keys.push(k); });
    if (all) {
      const T = keys.reduce((sum, k) => sum + at[k].b, 0);
      return keys.every((k) => at[k].b === T) ? null : { N: Math.max(1, T), rows: keys.map((k) => Object.assign({}, at[k], { a: T })) };
    }
    arr(addr).forEach((c) => {
      if (!isObj(c) || !isObj(c.user) || seen[c.user.id]) return;
      const b = isObj(c.before) ? c.before : {}, a = isObj(c.after) ? c.after : {};
      const kb = b.fam === 4 ? key(b) : null, ka = a.fam === 4 ? key(a) : null;
      if (kb === ka) return;
      seen[c.user.id] = 1;
      if (kb && at[kb]) mv[kb] = (mv[kb] || 0) - 1;
      if (ka) { if (!at[ka]) { at[ka] = { n: a.n || null, ip: a.n ? ipOfN(a.n) : "", b: 0 }; keys.push(ka); } mv[ka] = (mv[ka] || 0) + 1; }
    });
    if (!Object.keys(mv).length) return null;
    const N = Math.max(1, keys.reduce((sum, k) => sum + at[k].b, 0));
    return { N, rows: keys.map((k) => Object.assign({}, at[k], { a: Math.max(0, at[k].b + (mv[k] || 0)) })) };
  }
  function barsEl(B) {
    const bar = (n, now) => { const i = el("i"); i.style.width = Math.min(100, Math.round(n / B.N * 100)) + "%"; return el("span", { class: "kk-rg__bar" + (now ? " kk-rg__bar--now" : "") + (n ? "" : " is-empty") }, i); };
    // подпись — над рамкой, с одного x с «Что изменится» и «Выдать заново» (D-3317-mip-r1, замечание 1 к r1)
    return [el("p", { class: "kk-adr-dh", text: t("adr.ub.cap") }), el("div", { class: "gx-chg lv-chg kk-mip-chg" },
      el("div", { class: "kk-rg__bars" }, B.rows.map((x) => el("span", { class: "kk-rg__row" },
        el("span", { class: "kk-rg__n kk-mip-chg__n" }, numB(x.n), el("span", { text: x.ip || gHost().host || "—" })),
        el("span", { class: "kk-rg__pair", "aria-hidden": "true" }, bar(x.b, true), bar(x.a, false)),
        el("span", { class: "kk-rg__num" }, el("b", { text: String(x.a) }), " " + t("adr.of", { n: B.N })))),
        el("span", { class: "kk-rg__lg", "aria-hidden": "true" }, el("span", { class: "is-now", text: t("adr.now") }), el("span", { text: t("adr.after") }))))];
  }
  // «Выдать заново»: устройство · пользователь · протоколы · метка (жёсткая — «не подключится», мягкая — «выдать заново»).
  // Имена — данные (textContent)
  function reList(list) {
    return el("div", { class: "kk-mip-re", role: "list" }, list.map((x) => el("div", { class: "kk-mip-re__r", role: "listitem" },
      el("span", { class: "kk-mip-re__d" }, K.icon("file-text", 14), el("span", { text: nameOf(x.device) })), el("span", { class: "kk-mip-re__u", text: nameOf(x.user) }),
      el("span", { class: "kk-mip-re__k", text: arr(x.kinds).map(kindName).join(", ") || "—" }),
      x.hard ? el("span", { class: TD, text: t("adr.reHard") }) : el("span", { class: "gx-chip gx-wait gx-wait--soft gx-chip--tiny" }, K.icon("arrow-rotate-right", 14), el("span", { class: "gx-wait__t", text: t("adr.reSoft") })))));
  }
  // 409 confirm смены роли: устройства с файлами — списком, подписки, не забравшие новое, — строкой именами
  function devsBlock(data) {
    const ds = arr(data && data.devices).filter(isObj), files = ds.filter((x) => x.via !== "sub" && isObj(x.device)), subs = ds.filter((x) => x.via === "sub");
    const more = data && Number(data.more) > 0 ? Number(data.more) : 0, out = [];
    if (files.length) out.push(el("p", { class: "kk-adr-dh", text: t("adr.re") + ": " + K.tn("adr.reN", files.length) }), reList(files));
    if (subs.length || more) out.push(el("p", { class: "gx-p kk-mip-subs" }, subs.length ? el("b", { text: t("adr.reSubs") + ": " }) : null,
      subs.map((x) => nameOf(x.user)).join(", ") + (more ? (subs.length ? " · " : "") + t("adr.more", { n: more }) : "")));
    return out;
  }
  const backEl = (b) => el("div", { class: "kk-mip-back" }, el("span", { class: "kk-adr-f__l", text: t("adr.back2") }), el("code", { class: "kk-mip-back__c", text: b.cmd }), el("span", { class: "gx-hint", text: b.hint }));
  // «Как вернуть» (REV-3317-Sh7a З-3): команда ядра с прежним значением — role <ip> <роль>, give --mode | --v6 (без
  // --yes: ядро само покажет прогон и спросит); у «Не принимать» — аварийный путь сервера in --all (gw/mip.py BACK)
  const BACK_IN = () => ({ cmd: "kaskadctl gw addresses in --all", hint: t("adr.backIn") });
  const backWas = (cmd, x) => ({ cmd: "kaskadctl gw addresses " + cmd, hint: t("adr.backWas", { x }) });
  // окно А4: текст сервера (что спросит запись) → полоски «сейчас / после» → «Что изменится» (строки панели) → «Выдать
  // заново» → «Как вернуть». o.alt (у «Не принимать» адреса из выдачи) — основной кнопкой «Оставить в резерве» (ТЗ §3.5
  // п. 4: окно предлагает резерв первым). -> Promise<"go" | "alt" | false>
  function chgDialog(o, d, da) {
    return new Promise((resolve) => {
      const ch = isObj(d.changes) ? d.changes : {}, conf = arr(d.confirm).filter((x) => typeof x === "string" && x);
      const blocks = [];
      if (conf.length) blocks.push(el("p", { class: "gx-desc kk-mip-desc", text: conf.join(" ") }));
      const B = barsOf(ch.addr, o.all === true);
      if (B) blocks.push(...barsEl(B));
      const items = o.items ? o.items(ch, conf) : [];
      if (items.length) blocks.push(el("p", { class: "kk-adr-dh", text: t("adr.impact") }), el("ul", { class: "gx-impact" }, items.map((i) =>
        el("li", { class: "gx-impact__i" + (i[2] ? " gx-impact__i--warn" : "") }, el("span", { class: "gx-impact__m" }, K.icon(i[0], 14)), el("span", { text: i[1] })))));
      const re = arr(ch.reissue).filter(isObj);
      if (re.length) blocks.push(el("p", { class: "kk-adr-dh", text: t("adr.re") + ": " + K.tn("adr.reN", re.length) }), reList(re));
      if (o.back) blocks.push(backEl(o.back));
      let res = false;
      const dlg = K.openDialog({ stack: true, size: "600px", tone: o.tone || "warning", icon: o.icon || "triangle-exclamation", title: o.title, blocks, onClose: () => resolve(res) });
      dlg.box.classList.add("gx-dlg--risk");
      const go = (v) => () => { res = v; dlg.close(true); };
      const foot = [U.btn(t("c.cancel"), "tertiary", () => dlg.close(false), { md: true })];
      if (o.alt && da) foot.push(U.btn(o.btn, "danger", go("go"), { md: true }), U.btn(o.alt.btn, "primary", go("alt"), { md: true }));
      else foot.push(U.btn(o.btn, o.danger ? "danger" : "primary", go("go"), { md: true }));
      dlg.setFoot(foot);
    });
  }
  // запись с прогоном: ?dry=1 — что изменится и что спросит запись (ничего не пишет). Никто не переезжает, выдавать заново
  // некому и спрашивать нечего — запись сразу (тост со словами сервера); иначе — окно А4, согласие — запись, yes — только
  // если прогон его просил (иначе новое требование сервера после прогона — снова его окно, write → ask). Отказ прогона
  // (host_role, no_route, address_not_here…) — окно отказа со словами сервера, как у записи. Прогоном считается только
  // ответ с dry: true (REV-3317-Sh7a П-1): пустой или чужой — ошибка, без записи; прогон по другой версии документа
  // (П-7) — перечитать, без записи. «Оставить в резерве» — без yes (З-2): окно показало последствия «Не принимать», а
  // свои спросит сервер — его окно (write → ask)
  function change(o) {
    if (S.busy || !S.doc) return Promise.resolve(false);
    S.busy = true;
    const dry = (x) => x.call(x.body, true).then((d) => (isObj(d) && d.dry === true ? d : null));
    return Promise.all([dry(o), o.alt ? dry(o.alt).catch(() => null) : null]).then((res) => {
      S.busy = false;
      const d = res[0], da = res[1];
      if (!S.host || !S.doc) return false;                                 // ушли из части, пока шёл прогон
      if (!d) { K.toast(t("adr.errT"), "", "danger"); return false; }
      if (typeof d.ver === "string" && d.ver && d.ver !== S.doc.ver) { K.toast(t("adr.changed"), "", "warning"); return reload(false).then(() => false); }
      const ch = isObj(d.changes) ? d.changes : {};
      if (!arr(d.confirm).length && !arr(ch.addr).length && !arr(ch.reissue).length) return write(o);
      return chgDialog(o, d, da).then((pick) => {
        if (!pick) return false;
        if (pick === "alt") return write(o.alt);
        return write(Object.assign({}, o, { body: Object.assign({}, o.body, arr(d.confirm).length ? { yes: true } : {}) }));
      });
    }, (e) => {
      S.busy = false;
      if (dropped(e)) { K.toast(t("adr.errT"), (e && e.message) || "", "danger"); return false; }
      return refusal(o, e);
    });
  }
  // строки «Что изменится» панели: подписки переедут (уникальные пользователи changes.addr), закреплён у уровней
  // (give.items[].pinned), порты закроются («не принимать»)
  const subsMove = (ch) => { const u = {}; arr(ch.addr).forEach((c) => { if (isObj(c) && isObj(c.user)) u[c.user.id] = 1; }); return Object.keys(u).length; };
  // «Приём» (3.3.7.17): роль адреса — PUT …/role {ip, role}; «Не принимать» адреса из выдачи — окно с «Оставить в резерве»
  function setIn(r, code) {
    const it = gi(r), ip = r.ip, n = r.n, was = inCode(r), wasRole = Object.prototype.hasOwnProperty.call(ROLE, was) ? ROLE[was] : "";
    const hadEgress = code === "off" && egressOn(r);
    const famRows = isV6(ip) ? rows6() : rows4();
    const hasSameFamFallback = code === "off" && famRows.some((x) => x.ip !== ip && !gone(x) && inCode(x) !== "off" && egressOn(x));
    const o = { call: K.API.addresses.role, body: { ip, role: ROLE[code] }, title: t(code === "off" ? "adr.dlg.off" : code === "reserve" ? "adr.dlg.reserve" : "adr.dlg.give2", { ip }),
      btn: code === "off" ? t("adr.btn.off") : t("adr.seg." + code), danger: code === "off", tone: code === "off" ? "warning" : "accent", icon: code === "off" ? "triangle-exclamation" : "arrow-rotate-right",
      noTitle: t(code === "off" ? "adr.dlg.no" : "adr.dlg.noAny", { ip }), back: code === "off" ? BACK_IN() : wasRole ? backWas("role " + ip + " " + wasRole, t("adr.seg." + was)) : null,
      items: (ch) => {
        const out = [], k = subsMove(ch);
        if (k) out.push(["qr-code", K.tn("adr.chg.subs", k)]);
        if (code !== "accept_give" && it && it.pinned > 0) out.push(["triangle-exclamation", t("adr.chg.pinned", { n: n || "—", k: it.pinned }), 1]);
        if (code === "off") out.push(["lock", t("adr.dlg.ports", { ip })]);
        return out;
      } };
    if (code === "off" && inCode(r) === "accept_give" && !hostRow(r))
      o.alt = Object.assign({}, o, { body: { ip, role: "reserve" }, btn: t("adr.btn.reserve"), title: t("adr.dlg.reserve", { ip }), noTitle: t("adr.dlg.noAny"),
        danger: false, tone: "accent", icon: "arrow-rotate-right", back: backWas("role " + ip + " give", t("adr.seg.accept_give")) });
    return change(o).then((ok) => {
      if (ok) {
        if (code === "off") {
          S.egressOff[ip] = true;
          if (!isV6(ip) && hadEgress && !hasSameFamFallback && K.API && K.API.addresses && typeof K.API.addresses.out === "function") {
            K.API.addresses.out({ ip, on: false, ver: S.doc && S.doc.ver }).then(() => reload(false)).catch(() => {});
          }
          if (hadEgress && !hasSameFamFallback) {
            K.toast(t("adr.guard.egressClearedT", { ip }), t("adr.guard.egressClearedD", { ip, fam: isV6(ip) ? "IPv6" : "IPv4" }), "warning");
          }
          paint();
        } else {
          delete S.egressOff[ip];
        }
      }
      return ok;
    });
  }
  // «Как раздавать» и «Строки IPv6» сервера — PUT …/give {mode} | {v6}
  function setMode(m) {
    const g = G() || {}, was = MODES.find((x) => x[0] === g.mode);
    return change({ call: K.API.addresses.give, body: { mode: m[0] }, title: t(m[3]), btn: t(m[4]), tone: "accent", icon: "arrow-rotate-right", all: m[0] === "all",
      back: was ? backWas("give --mode " + was[0], t(was[1])) : null,
      items: (ch, conf) => {
        const out = [], k = subsMove(ch);
        if (k && !conf.length) out.push(["qr-code", K.tn("adr.chg.subs", k)]);    // запись спросит — текст сервера уже говорит
        // из «микса» строка пользователя переезжает на адрес для клиентов (changes.addr), из «один адрес» — нет (З-1)
        if (m[0] === "all") out.push(["list-check", t(g.mode === "mix" ? "adr.chg.rowsMix" : "adr.chg.rows")]);
        if (g.mode === "all") out.push(["list-check", t("adr.chg.rowsOff")]);
        return out;
      } });
  }
  function setV6(v, label) {
    const g = G() || {}, was = g.v6_src === "auto" ? "auto" : g.v6;              // «по умолчанию» возвращает --v6 auto
    const wl = was === "auto" ? "adr.def" : was === "on" ? "adr.v6.on" : was === "off" ? "adr.v6.off" : "";
    return change({ call: K.API.addresses.give, body: { v6: v }, title: t("adr.dlg.v6", { x: label }), btn: t("adr.btn.go"), tone: "accent", icon: "arrow-rotate-right",
      back: wl ? backWas("give --v6 " + was, t(wl)) : null,
      items: (ch, conf) => { const k = subsMove(ch); return k && !conf.length ? [["qr-code", K.tn("adr.chg.subs", k)]] : []; } });
  }
  // Ш9 «Убирать замолчавшие адреса» — строго отдельным телом {drop_dark: bool, ver} (api.py:1099 отвергает смешивание с mode/v6/ip6/rotate)
  function setDropDark(nextOn) {
    const on = !!nextOn;
    return change({
      call: K.API.addresses.give,
      body: { drop_dark: on },
      title: t(on ? "adr.dlg.dropDarkOn" : "adr.dlg.dropDarkOff"),
      btn: t(on ? "adr.btn.dropDarkOn" : "adr.btn.dropDarkOff"),
      tone: on ? "accent" : "warning",
      icon: "arrow-rotate-right",
      noTitle: t("adr.dlg.noAny"),
      back: backWas("give --drop-dark " + (on ? "off" : "on"), t(on ? "adr.rot.off" : "adr.btn.dropDarkOn")),
      items: (ch, conf) => { const k = subsMove(ch); return k && !conf.length ? [["qr-code", K.tn("adr.chg.subs", k)]] : []; },
    });
  }
  // Ш10 «Смена адреса подписки» — {rotate: 1..90 | null, ver}; при выключении активной ротации 409 confirm → повтор с yes: true
  function setRotate(nextDays, undo) {
    const was = rotateDays();
    const val = typeof nextDays === "number" && isFinite(nextDays) && nextDays >= 1 && nextDays <= 90 ? Math.floor(nextDays) : null;
    const wasArg = was === null ? "off" : String(was);
    const wasLbl = was === null ? t("adr.rot.off") : t("adr.rot.every", { n: was });
    return change({
      call: K.API.addresses.give,
      body: { rotate: val },
      title: val === null ? t("adr.dlg.rotOff") : t("adr.dlg.rotOn", { n: val }),
      btn: val === null ? t("adr.btn.rotOff") : t("adr.btn.go"),
      tone: val === null ? "warning" : "accent",
      icon: "arrow-rotate-right",
      noTitle: t("adr.dlg.noAny"),
      undo,
      back: backWas("give --rotate " + wasArg, wasLbl),
      items: (ch, conf) => { const k = subsMove(ch); return k && !conf.length ? [["qr-code", K.tn("adr.chg.subs", k)]] : []; },
    });
  }
  // Ш9 «Вернуть» замолчавший адрес в выдачу — PUT /api/gw/addresses/back {ip, yes?, ver} (?dry=1 поддерживается)
  function restoreDark(r) {
    if (!r || !r.ip) return Promise.resolve(false);
    const backFn = (K.API && K.API.addresses && K.API.addresses.back)
      || (K.api && K.api.addresses && K.api.addresses.back)
      || ((body, dry) => K.req("PUT", "/api/gw/addresses/back" + (dry ? "?dry=1" : ""), body));
    return change({
      call: backFn,
      body: { ip: r.ip },
      title: t("adr.dlg.backDark", { ip: r.ip }),
      btn: t("adr.backDark"),
      tone: "accent",
      icon: "arrow-rotate-right",
      noTitle: t("adr.dlg.noAny"),
      items: (ch, conf) => { const k = subsMove(ch); return k && !conf.length ? [["qr-code", K.tn("adr.chg.subs", k)]] : []; },
    });
  }
  function setGive(ip6, shown) {
    const on = !!ip6;
    return write({ call: K.API.addresses.give, body: { ip6: ip6 || null }, title: t(on ? "adr.dlg.give" : "adr.dlg.giveOff", { ip: shown }), tone: "accent", icon: "arrow-rotate-right",
      mv: { a: on ? "IPv4" : "IPv4 + IPv6", ax: "on", as: t(on ? "adr.mv.v4" : "adr.mv.v46now"), b: on ? "IPv4 + IPv6" : "IPv4", bx: "on", bs: t(on ? "adr.mv.v46" : "adr.mv.v46off") },
      btn: t(on ? "adr.btn.give" : "adr.btn.giveOff"), q: false });
  }
  // «Для выхода: нет» на адресе, с которого что-то идёт: сервер переносит на «напрямую» (если он «для выхода») или
  // на первый другой адрес «для выхода» с путём наружу — панель называет его заранее в «было → станет»
  function setOut(r, on) {
    const used = usedBy(r.ip), d = directIp();
    const others = rows4().filter((x) => x.ip !== r.ip && outOk(x) && a4(x.ip).route_ok !== false).map((x) => x.ip);
    const to = d && d !== r.ip && others.indexOf(d) >= 0 ? d : others[0] || "";
    return write({ call: K.API.addresses.out, body: { ip: r.ip, on }, title: t(on ? "adr.dlg.on" : "adr.dlg.outOff", { ip: r.ip }), tone: "accent", icon: "arrow-right-arrow-left",
      mv: !on && to ? { a: r.ip, ax: "on", as: t("adr.mv.now", { x: used.length ? shortList(used) : t("adr.mv.nothing") }), b: to, bx: "on", bs: t("adr.mv.then", { x: used.length ? shortList(used) : t("adr.mv.nothing") }) } : null,
      btn: t("adr.btn.move"), q: false });
  }
  const setDirect = (ip, undo) => write({ call: K.API.addresses.direct, body: { ip }, title: t("adr.oDirect"), undo });
  const setExit = (x, ip, undo) => write({ call: K.API.addresses.exit, body: { id: x.id, ip }, title: exTitle(x), undo });
  // «Сбросить выбор» (решение координатора 6): подтверждение — только если сервер его просит (выдан IPv6: xray
  // перезапустится), иначе ссылка и тост с текстом сервера
  const resetRoles = () => write({ call: K.API.addresses.reset, body: {}, title: t("adr.dlg.reset"), tone: "accent", icon: "arrow-rotate-right", btn: t("adr.btn.reset"), q: false });
  // F12б: без yes сервер отвечает 409 need: "confirm" с планом (какие выходы с какого адреса, ноги AmneziaWG, что видят
  // сайты) — окно; разносить нечего — 200 с текстом (тост); адресов «для выхода» меньше двух — отказ словами
  const spread = () => write({ call: K.API.addresses.spread, body: {}, title: t("adr.dlg.spread"), tone: "accent", icon: "arrow-right-arrow-left", btn: t("adr.btn.spread"), q: false,
    kindOf: (res) => (arr(res.moves).length ? "success" : "warning") });
  // смена префикса: роль приёма IPv6 и выдача — со старого адреса на новый (приём, затем выдача)
  function moveRole(p) {
    const s = mip().in6 || {}, inOld = (ip) => net64(ip) === p.old.toLowerCase();
    const list = arr(s.list), g = give6().ip;
    const step2 = () => (g && inOld(g) ? setGive(p.ip, p.ip) : Promise.resolve(true));
    if (!s.all && list.some(inOld)) {
      const want = list.filter((ip) => !inOld(ip)).concat(list.indexOf(p.ip) < 0 ? [p.ip] : []);
      return write({ call: K.API.addresses.in6, body: { ips: want }, title: t("adr.dlg.move", { ip: p.ip }), btn: t("adr.btn.go") }).then((ok) => (ok ? step2() : ok));
    }
    return step2();
  }

  // ── часть ────────────────────────────────────────────────────────────────────────────────────────────────────────
  // перерисовка «Настроек» (смена ширины, данные ядра) строит часть заново: раскрытая строка и адрес во весь экран
  // остаются (сбрасывает их уход из части — leave), прочитанное рисуется сразу, свежее — следом
  function build(box) {
    if (S.unsub) S.unsub();
    S.host = box;
    S.unsub = K.alertSub((e) => { if (e && e.kind === "ip6_prefix_changed") { S.ev = e; reload(false); } });
    paint();
    reload(false);
  }
  function leave() {
    closeColsPop(false);
    if (S.unsub) { S.unsub(); S.unsub = null; }
    if (fitRO) { fitRO.disconnect(); fitRO = null; }
    S.host = null; S.det = ""; S.open = ""; S.seq++; S.busy = false;
    S.vless.seq++; S.vless.busy = false;
  }
  K.part("addresses", {
    build, leave,
    phoneDetail: () => !!S.det && K.isPhone(),
    // строка телефона «4 IPv4 · 2 IPv6» — тем же счётом, что группы «Адресов» (М1 = Д1): адрес, которого на сервере нет,
    // считается; без хвоста «нет на сервере» (D-3315-view-adr-r2 М1: на узком экране обрежется первым, предупреждение —
    // у строки адреса)
    counts: () => (S.doc ? { v4: rows4().length, v6: rows6().length } : null),
    prefetch: () => { if (S.doc || S.asked) return; S.asked = true; reload(false); },
    pure: { net64, pfxOf, shortIps, v6groups, v6str, schPick,
      // 3.3.7.17: решения «Приёма» и «Выдачи» над данным ответом GET — для проверок в node (S.doc на время вызова)
      withDoc: (d, f, vless) => {
        const was = S.doc, wasV = Object.assign({}, S.vless);
        const restore = () => { S.doc = was; Object.assign(S.vless, wasV); };
        S.doc = d;
        if (vless !== undefined) {
          S.vless.doc = vless;
          S.vless.fp = isObj(vless) ? String(vless.fp || "chrome") : "";
          S.vless.alpn = isObj(vless) ? String(vless.alpn || "http/1.1") : "";
          S.vless.absent = !vless;
          S.vless.busy = false;
        }
        try {
          const res = f({ inModel, giveLane, lanes, barsOf, usersShort, giveBlock, mapBlock, detBlock, barsEl, subPreviewBlock, v6EntryHintBlock, vlessTlsCard, loadVless, saveVless, egressOn, listenGuard, giveGuard, egressGuard, toolbarBlock, listBlock, dropDarkOn, rotateDays, isRowDark, setDropDark, setRotate, restoreDark, S });
          if (res && typeof res.then === "function") return res.then((v) => { restore(); return v; }, (e) => { restore(); throw e; });
          restore();
          return res;
        } catch (e) { restore(); throw e; }
      } },
  });
})();
