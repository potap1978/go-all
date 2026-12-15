/* Kaskad v3.3.7.16 (Ф1, Ф2, Ф10, Ф15) — демо групп пользователей, пути по уровням и шаблонов для ?mock=1 (поверх
   dev-mock.js) по договору k3/handoff/briefs/CONTRACT-3316-cfg.md §2, §3, §5, §6, §7, §10:
   - GET/POST /api/gw/ugroups, GET/PUT/DELETE /api/gw/ugroups/<id> — ?dry=1 («Что изменится» без записи, отдаёт текущую
     ver), ver у PUT и DELETE (нет — 400 ver_required, другая — 409 object_changed, нет группы — 404 gone), имя занято —
     400 ugroup_name_taken, пользователь уходит из прежней группы (moved); строка группы — с path/sub, как cfg.ugroup_row;
   - А2: GET /api/gw/ugroups/<id>/paths (карта пути), GET/PUT /api/gw/cfg/<user|device|ugroup>/<id> — поля «Куда» и
     «Российские сайты» с «откуда» (§6.1), подписка (skipped, title — §10 п. 1), ver раздела; PUT — ровно одно из
     value/tpl/inherit, ?dry=1, ver, «мимо выходов» без direct_ok — 409 direct_ok со списком (§3 п. 2), битая ссылка — блок;
   - А4: POST /api/gw/cfg/<level>/<id>/unlink (не связано — 400 field: section, §10 п. 5; подписка устройства и группы —
     400 «в следующих выпусках»), GET/POST /api/gw/templates, GET/PUT/DELETE /api/gw/templates/<id> (выданный без
     outcome — 409 need, sub_inherit — §10 п. 4), POST /api/gw/templates/<id>/issue (targets строго, §10 п. 3; grant
     неустановленного протокола — 409 not_installed, п. 9; встроенный — копией); «Что изменится» — path, direct, block,
     sub, grant;
   - Ф9 (натяжка АБ): GET /api/gw/users/<id>/sub/plan — «Как увидит приложение» (как userpage.sub_plan, без ключей).
   В демо у «Семьи» свой путь группы, у «Гостей» — ссылка на шаблон, которого уже нет (битая: путь в блоке, подписка как
   без рецепта); у «Мамы» свой рецепт подписки; «Ноутбук Папы» связан со своим шаблоном «Дом» (путь). Только для
   проверки вида без сервера.
   v3.3.7.17 Ш7б (CONTRACT-3317-give §5, SPEC-R4 §3.7, §4.1–§4.6): раздел addr карточки уровня ({pin, v6, now у
   устройства, ver}; PUT {section: "addr", value: {pin?, v6?} | inherit, yes?} с ?dry=1 — {changes.addr, confirm}, IPv6 у
   устройства без yes — 409 need: "confirm", невыдаваемый номер — 400 pin_none, IPv6 выше устройства — 400 pin6_level),
   строки плана подписки с addr ({how, n, fam, ip, host, by, why}) и строки рецепта с адресом (повтор — same_line,
   адрес не выдаётся — addr_off / addr_none, нет IPv6 — no_v6), addr в ответе выдачи и пометка host в «ждут новых
   настроек». Сцена adr=give… (как dev-mock-adr.js): адреса 1 · 192.0.2.10 (для клиентов), 2 · .20, 3 · .30, 4 ·
   2001:db8:10::5, в реестре ещё 5 (резерв); у «Папы» закреплён адрес 5 (не выдаётся — pin_off), рецепт «Мамы» — VLESS
   как выдача, VLESS адрес 2, AmneziaWG 3.1, Hysteria2 все адреса (доска kaskad-mip r2, Р1, Р2, К1, К2). Без сцены —
   один адрес для клиентов 203.0.113.5.
   ?ug=long — у «Семьи» имя на 40 знаков (предел pages/ugroups.js MAX_NAME): метка группы
   в строках «Пользователей» на телефоне, планшете и в таблице (детектор, вид people&ug=long; REV-3316-pull-r3 Н1, Н2).
   ?tpl=long — свой шаблон с именем копии встроенного «Подписка: VLESS, затем AmneziaWG (копия)», «Семья» связана с ним
   путём и подпиской: «из шаблона «…»» в колонках «Списка групп» и имя в «Шаблонах» на 1440 (стенд T-3316, детектор lvrow). */
(function (g) {
  'use strict';
  var M = g.KASKAD_MOCK;
  if (!M || !M.fetch) { return; }
  var base = M.fetch;
  var EN = function () { return typeof document !== 'undefined' && document.documentElement.lang === 'en'; };
  var L = function (ru, en) { return EN() ? en : ru; };
  var DEAD_TPL = 't-0dead0';                            // шаблона уже нет: ссылка «Гостей» битая
  var UG_LONG = /[?&]ug=long(&|$)/.test((g.location && g.location.search) || '');
  var TPL_LONG = /[?&]tpl=long(&|$)/.test((g.location && g.location.search) || '');
  var groups = [{ id: 'ug-5a6b7c', name: UG_LONG ? L('Семья и близкие друзья из соседнего дома', 'Family and close friends from next door') : L('Семья', 'Family'), users: ['u-1a2b3c4d', 'u-5e6f7a8b'],
    path: { route: { via: 'pool', fail: 'block' }, rules: 'ru_direct', ru_via: 'direct' } },
  { id: 'ug-8d9e0f', name: L('Гости', 'Guests'), users: ['u-9c0d1e2f'], cfg: { path: { tpl: DEAD_TPL }, sub: { tpl: DEAD_TPL } } }];
  if (TPL_LONG) { delete groups[0].path; groups[0].cfg = { path: { tpl: 't-4d5e6f' }, sub: { tpl: 't-4d5e6f' } }; }
  var CFGS = { 'u-1a2b3c4d': { sub: { own: { v: 1, title: L('Семья', 'Family'), rows: [{ kind: 'vless' }, { kind: 'awg3' }] } } } };
  var NO_CHANGES = function () { return { path: [], direct: [], block: [] }; };

  function ver(x) {                                     // 12 hex от канонического JSON (как policy_ops.ver_of по виду)
    var s = JSON.stringify(x), h1 = 5381, h2 = 52711;
    for (var i = 0; i < s.length; i++) { var c = s.charCodeAt(i); h1 = (h1 * 33) ^ c; h2 = (h2 * 31) ^ c; }
    return ((h1 >>> 0).toString(16) + '00000000').slice(0, 6) + ((h2 >>> 0).toString(16) + '00000000').slice(0, 6);
  }
  var view = function (x) { return Object.assign({ id: x.id, name: x.name, users: x.users.slice(), ver: ver(x) }, groupRow(x)); };
  var find = function (id) { return groups.filter(function (x) { return x.id === id; })[0] || null; };
  function json(status, doc) { return Promise.resolve(new Response(JSON.stringify(doc), { status: status, headers: { 'Content-Type': 'application/json' } })); }
  var refuse = function (status, code, text, data) { return json(status, { ok: false, error: text, code: code, data: data || null }); };
  function bodyOf(init) { try { var b = JSON.parse((init && init.body) || '{}'); return b && typeof b === 'object' ? b : {}; } catch (e) { return {}; } }
  function moved(users, self) {                         // кто перейдёт из другой группы
    var out = [];
    (users || []).forEach(function (uid) {
      groups.forEach(function (x) { if (x.id !== self && x.users.indexOf(uid) >= 0) out.push({ user: uid, from: { id: x.id, name: x.name } }); });
    });
    return out;
  }
  function take(users, self) { groups.forEach(function (x) { if (x.id !== self) x.users = x.users.filter(function (u) { return users.indexOf(u) < 0; }); }); }
  function nameBad(name, self) {
    if (typeof name !== 'string' || !name.trim() || name.length > 40) return refuse(400, 'field', L('Имя группы — от 1 до 40 знаков.', 'A group name is 1 to 40 characters.'), { field: 'name' });
    var key = name.trim().toLowerCase();
    if (groups.some(function (x) { return x.id !== self && x.name.toLowerCase() === key; })) return refuse(400, 'ugroup_name_taken', L('Группа «' + name + '» уже есть — выберите другое имя.', 'The group “' + name + '” exists — choose another name.'));
    return null;
  }
  function verBad(x, b, dry) {
    if (dry) return null;
    if (!b.ver) return refuse(400, 'ver_required', L('Нет ver — обновите страницу.', 'No ver — reload the page.'));
    if (b.ver !== ver(x)) return refuse(409, 'object_changed', L('Группу уже изменили — обновите страницу.', 'The group was changed — reload the page.'), { ver: ver(x) });
    return null;
  }

  // ── путь по уровням (А2; CONTRACT §6) и шаблоны (А4; §7, §10) ──────────
  var SERVER = function () { return [{ level: 'server', id: null, name: null }]; };
  var SAFE_ROUTE = { via: 'block', fail: 'block' }, SAFE_RU = { rules: 'all_exit', ru_via: 'direct' };
  var isObj = function (x) { return !!x && typeof x === 'object' && !Array.isArray(x); };
  var clone = function (x) { return x === undefined ? undefined : JSON.parse(JSON.stringify(x)); };
  var db = function () { return (M.db && M.db()) || { users: [], devices: [], gw: {}, rules: {}, inbounds: {} }; };
  var byId = function (list, id) { return (list || []).filter(function (x) { return x.id === id; })[0] || null; };
  var groupOf = function (uid) { return groups.filter(function (x) { return x.users.indexOf(uid) >= 0; })[0] || null; };
  var lv = function (level, o) { return { level: level, id: o ? o.id : null, name: o ? o.name : null }; };
  var fld = function (value, src, from, tpl, broken) { return { value: clone(value), src: src, from: from, tpl: tpl || null, broken: broken || null }; };
  var ruOwn = function (o) { return o && typeof o.ru_via === 'string' && o.ru_via !== 'inherit' ? o.ru_via : null; };
  var rt = function (r) { return { via: r && r.via ? r.via : 'pool', fail: r && r.fail ? r.fail : 'block' }; };
  var TPL_MAX = 50;
  // встроенные — как templates.BUILTIN (выдаются копией, не правятся); свой «Дом» связан с «Ноутбуком Папы» (путь)
  var BUILTIN = [
    { id: 'b-exits', name: L('Всё через выходы', 'All through exits'), sections: { path: { route: { via: 'pool', fail: 'block' }, rules: 'all_exit', ru_via: 'direct' } } },
    { id: 'b-ru-direct', name: L('Россия напрямую', 'Russia direct'), sections: { path: { route: { via: 'pool', fail: 'block' }, rules: 'ru_direct', ru_via: 'direct' } } },
    { id: 'b-sub-vless-awg', name: L('Подписка: VLESS, затем AmneziaWG', 'VLESS, then AmneziaWG'),
      sections: { sub: { v: 1, rows: [{ kind: 'vless', addr: 'main' }, { kind: 'awg3', addr: 'main' }, { kind: 'awg2', addr: 'main' }, { kind: 'awg1', addr: 'main' }] } } }];
  var tpls = [{ id: 't-4d5e6f', name: TPL_LONG ? L('Подписка: VLESS, затем AmneziaWG (копия)', 'Subscription: VLESS, then AmneziaWG (copy)')
    : L('Дом', 'Home'), from_builtin: null, sections: {
    path: { route: { via: 'pool', fail: 'direct' }, rules: 'ru_direct', ru_via: 'direct' },
    sub: { v: 1, title: L('Дом', 'Home'), rows: [{ kind: 'awg3', addr: 'main' }, { kind: 'vless', addr: 'main' }] } } }];
  CFGS['d-f5a6b7c8'] = { path: { tpl: 't-4d5e6f' } };
  var tplOf = function (id) { return tpls.filter(function (t) { return t.id === id; })[0] || null; };
  var builtinOf = function (id) { return BUILTIN.filter(function (t) { return t.id === id; })[0] || null; };
  function cfgOf(level, o) { return level === 'ugroup' ? (isObj(o.cfg) ? o.cfg : {}) : (CFGS[o.id] || {}); }
  var linkOf = function (level, o, section) { var c = cfgOf(level, o)[section]; return isObj(c) && typeof c.tpl === 'string' ? c.tpl : null; };
  function tsrc(tid, section) {                         // связь с шаблоном: его раздел или битая ссылка (нет шаблона / раздела)
    var t = tplOf(tid), ref = { id: tid, name: t ? t.name : tid }, v = t && isObj(t.sections) ? t.sections[section] : null;
    if (!t) return { tpl: ref, val: null, broken: { why: 'no_tpl', ref: tid } };
    return isObj(v) ? { tpl: ref, val: v, broken: null } : { tpl: ref, val: null, broken: { why: 'bad_section', ref: tid } };
  }
  function linked(level, o, from) {                     // источник пути уровня по его связи с шаблоном
    var link = linkOf(level, o, 'path'), s = link ? tsrc(link, 'path') : null;
    return s ? { src: 'tpl', from: from, tpl: s.tpl, path: s.val, broken: s.broken } : null;
  }
  function gsrc(g, from) {                              // источник пути группы: её шаблон или свой путь
    return linked('ugroup', g, from) || (isObj(g.path) ? { src: from.length > 1 ? 'ugroup' : 'own', from: from, tpl: null, path: g.path, broken: null } : null);
  }
  function fromSrc(s, f) {
    var v = f === 'route' ? (s.path ? rt(s.path.route) : SAFE_ROUTE) : (s.path ? { rules: s.path.rules, ru_via: s.path.ru_via } : SAFE_RU);
    return fld(v, s.src, s.from, s.tpl, s.broken);
  }
  function serverPath() {
    var d = db();
    return { route: fld(rt(d.gw && d.gw.route), 'default', SERVER()), ru: fld({ rules: (d.rules && d.rules['default']) || 'all_exit', ru_via: 'direct' }, 'default', SERVER()) };
  }
  function groupPath(g) {                               // как cfg._path_of_group: шаблон, свой путь, иначе путь сервера
    var s = gsrc(g, [lv('ugroup', g)]);
    return s ? { route: fromSrc(s, 'route'), ru: fromSrc(s, 'ru') } : serverPath();
  }
  function personPath(level, o) {                       // как cfg._path_of_person: своё / связь устройства, своё / связь пользователя, группа, сервер
    var dev = level === 'device' ? o : null, user = dev ? byId(db().users, dev.user) : o, g = user ? groupOf(user.id) : null, srv = serverPath();
    var ds = dev ? linked('device', dev, [lv('device', dev)]) : null, us = user ? linked('user', user, [lv('user', user)]) : null;
    var gs = g ? gsrc(g, [lv('user', user), lv('ugroup', g)]) : null;
    var ownRu = function (x) { return !!x && !!(x.rules || ruOwn(x)); };
    var ruVal = { rules: (dev && dev.rules) || (user && user.rules) || srv.ru.value.rules, ru_via: ruOwn(dev) || ruOwn(user) || 'direct' };
    var route = dev && dev.route ? fld(rt(dev.route), 'own', [lv('device', dev)]) : ds ? fromSrc(ds, 'route') :
      user && user.route ? fld(rt(user.route), 'own', [lv('user', user)]) : us ? fromSrc(us, 'route') : gs ? fromSrc(gs, 'route') : srv.route;
    var ru = ownRu(dev) ? fld(ruVal, 'own', [lv('device', dev)]) : ds ? fromSrc(ds, 'ru') :
      ownRu(user) ? fld(ruVal, 'own', [lv('user', user)]) : us ? fromSrc(us, 'ru') : gs ? fromSrc(gs, 'ru') : srv.ru;
    return { route: route, ru: ru };
  }
  function subOf(level, o) {                            // как карточка А4: первый уровень с cfg.sub; битая ссылка — skipped, строки как без рецепта
    var chain = [[level, o]], user = level === 'device' ? byId(db().users, o.user) : level === 'user' ? o : null;
    if (level === 'device' && user) chain.push(['user', user]);
    var g = user ? groupOf(user.id) : null;
    if (g) chain.push(['ugroup', g]);
    var out = { value: null, src: 'default', from: SERVER(), tpl: null, skipped: [] };
    for (var i = 0; i < chain.length; i++) {
      var s = cfgOf(chain[i][0], chain[i][1]).sub, at = [lv(chain[i][0], chain[i][1])];
      if (!isObj(s)) continue;
      if (typeof s.tpl === 'string') {
        var t = tsrc(s.tpl, 'sub');
        out = { value: clone(t.val), src: 'tpl', from: at, tpl: t.tpl, skipped: out.skipped.concat(t.broken ? [{ level: chain[i][0], id: chain[i][1].id, why: t.broken.why === 'no_tpl' ? 'no_tpl' : 'no_section' }] : []) };
        break;
      }
      if (s.own) { out = { value: clone(s.own), src: 'own', from: at, tpl: null, skipped: out.skipped }; break; }
    }
    out.title = { value: null, src: 'default', from: SERVER(), tpl: null };
    for (var j = 0; j < chain.length; j++) {            // название — от пользователя вверх (§10 п. 1): у устройства своего нет
      var lvl = chain[j][0], c = cfgOf(lvl, chain[j][1]).sub, rec = null, ref = null, src = 'own';
      if (lvl === 'device' || !isObj(c)) continue;
      if (typeof c.tpl === 'string') { var tt = tsrc(c.tpl, 'sub'); if (tt.broken) break; rec = tt.val; ref = tt.tpl; src = 'tpl'; }
      else if (c.own) rec = c.own;
      if (isObj(rec) && rec.title) { out.title = { value: rec.title, src: src, from: [lv(lvl, chain[j][1])], tpl: ref }; break; }
    }
    return out;
  }
  function pathVer(level, o) { return level === 'ugroup' ? ver(o) : ver({ route: o.route || null, rules: o.rules || null, ru_via: o.ru_via || null, cfg_path: cfgOf(level, o).path || null }); }
  function subVer(level, o) { return level === 'ugroup' ? ver(o) : ver({ cfg_sub: cfgOf(level, o).sub || null }); }
  function show(level, o) {
    var p = level === 'ugroup' ? groupPath(o) : personPath(level, o);
    return { level: level, id: o.id, name: o.name, path: { route: p.route, ru: p.ru, ver: pathVer(level, o) }, sub: Object.assign(subOf(level, o), { ver: subVer(level, o) }),
      addr: Object.assign(aCard(level, o), { ver: aVer(level, o) }) };
  }
  function groupRow(x) {                                // как cfg.ugroup_row: строка группы в списке
    var p = groupPath(x), s = subOf('ugroup', x);
    // sub.broken — ссылка остановила цепочку (шаблона нет, в нём нет подписки): строки как без рецепта (REV-3316-pull Н4)
    var stop = s.src !== 'default' && s.skipped.some(function (k) { return k.level === 'ugroup' && (k.why === 'no_tpl' || k.why === 'no_section'); });
    return { path: { src: p.route.src, tpl: p.route.tpl, broken: !!(p.route.broken || p.ru.broken) }, sub: { src: s.src, tpl: s.tpl, broken: stop } };
  }
  var who = function (d) { var u = byId(db().users, d.user) || {}; return { device: { id: d.id, name: d.name }, user: { id: u.id || null, name: u.name || null } }; };
  function devicesOf(level, o) {
    var all = db().devices || [];
    if (level === 'device') return [o];
    var uids = level === 'user' ? [o.id] : o.users;
    return all.filter(function (d) { return uids.indexOf(d.user) >= 0; });
  }
  function paths(g) {
    var rows = [];
    g.users.forEach(function (uid) {
      var u = byId(db().users, uid) || { id: uid, name: null };
      (db().devices || []).filter(function (d) { return d.user === uid; }).forEach(function (d) {
        var p = personPath('device', d);
        rows.push({ device: { id: d.id, name: d.name }, user: { id: uid, name: u.name }, route: p.route, ru: p.ru });
      });
    });
    return { ver: ver(g), devices: rows };
  }
  function leak(p) { return !p ? 0 : p.via === 'direct' ? 2 : p.via === 'block' ? 0 : p.fail === 'direct' ? 1 : 0; }
  function snap(devs) {
    var out = {};
    devs.forEach(function (d) {
      var p = personPath('device', d), s = subOf('device', d);
      out[d.id] = { p: { via: p.route.value.via, fail: p.route.value.fail, rules: p.ru.value.rules, ru_via: p.ru.value.ru_via },
        b: { route: p.route.broken ? { src: p.route.src, why: p.route.broken.why } : null, ru: p.ru.broken ? { src: p.ru.src, why: p.ru.broken.why } : null },
        s: JSON.stringify([s.value, s.src]), a: (d.access || []).slice() };
    });
    return out;
  }
  function diff(devs, was, now) {                       // как cfg.diff и А4: path, direct, block, sub, grant
    var out = { path: [], direct: [], block: [], sub: [], grant: [] };
    devs.forEach(function (d) {
      var a = was[d.id], b = now[d.id];
      if (JSON.stringify(a.p) !== JSON.stringify(b.p)) out.path.push(Object.assign(who(d), { before: a.p, after: b.p }));
      if (leak(b.p) > leak(a.p)) out.direct.push(Object.assign(who(d), { via: b.p.via, fail: b.p.fail }));
      ['route', 'ru'].forEach(function (f) { if (b.b[f] && !a.b[f]) out.block.push(Object.assign(who(d), { field: f, src: b.b[f].src, why: b.b[f].why })); });
      if (a.s !== b.s) out.sub.push(who(d));
      var got = b.a.filter(function (k) { return a.a.indexOf(k) < 0; });
      if (got.length) out.grant.push(Object.assign(who(d), { kinds: got }));
    });
    return out;
  }
  var VIA = /^(pool|direct|block|exit:e-[0-9a-f]{10}|group:(main|g-[0-9a-f]{6}))$/;
  function pathBad(v) {
    return !(isObj(v) && isObj(v.route) && VIA.test(String(v.route.via)) && (v.route.fail === 'block' || v.route.fail === 'direct') &&
      (v.rules === 'all_exit' || v.rules === 'ru_direct') && (v.ru_via === 'direct' || /^g-[0-9a-f]{6}$/.test(String(v.ru_via))));
  }
  var fieldBad = function (f, text) { return refuse(400, 'field', text || L('Неверное поле «' + f + '».', 'Wrong field “' + f + '”.'), { field: f }); };
  var extraOf = function (b, allowed) { return Object.keys(b).filter(function (k) { return allowed.indexOf(k) < 0; })[0]; };
  var goneOf = function (level, id) { var x = {}; x[level] = id; return refuse(404, 'gone', L('Объекта уже нет — обновите страницу.', 'It is gone — reload the page.'), x); };
  var findLevel = function (level, id) { return level === 'ugroup' ? find(id) : byId(level === 'user' ? db().users : db().devices, id); };
  var later = function (f) { return fieldBad(f, L('Свой рецепт группы и устройства — в следующих выпусках.', 'An own recipe of a group or a device — in later versions.')); };
  // одна запись по договору §3: снимок → правка → «Что изменится» → dry откатывает, «мимо выходов» без direct_ok — 409
  // следующее устройство пользователя (как cfg._next_path): путь самого пользователя — {id: leak}
  function nextLeaks() {
    var out = {};
    db().users.forEach(function (u) { var r = personPath('user', u).route.value; out[u.id] = leak({ via: r.via, fail: r.fail }); });
    return out;
  }
  function write(devs, b, dry, fn, answer) {
    var keep = clone({ g: groups, c: CFGS, t: tpls, u: db().users, d: db().devices });
    var was = snap(devs), was2 = nextLeaks(), res = fn(), now = snap(devs), now2 = nextLeaks(), changes = diff(devs, was, now);
    // как cfg.users_direct + cfg.unlisted: у пользователя новые устройства пойдут мимо выходов, а его устройств в списке нет
    // (нет устройств, у каждого свой маршрут, участник смешанной группы) — changes.direct_users и тот же 409 (З2, П4, П7)
    var named = {}; changes.direct.forEach(function (x) { named[x.user.id] = 1; });
    var dusers = db().users.filter(function (u) { return !named[u.id] && now2[u.id] > 0 && now2[u.id] > (was2[u.id] || 0); }).map(function (u) { return { id: u.id, name: u.name }; });
    if (dusers.length) changes.direct_users = dusers;
    var undo = function () {
      groups = keep.g; CFGS = keep.c; tpls = keep.t;
      var d = db(); d.users.splice.apply(d.users, [0, d.users.length].concat(keep.u)); d.devices.splice.apply(d.devices, [0, d.devices.length].concat(keep.d));
    };
    if (res && res.refused) { undo(); return res.refused; }
    if (dry) { undo(); return json(200, Object.assign({ ok: true, dry: true, changes: changes }, answer(true, res))); }
    if ((changes.direct.length || dusers.length) && b.direct_ok !== true) {
      undo();
      var n = changes.direct.length || dusers.length, ru = n % 10 === 1 && n % 100 !== 11 ? 0 : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? 1 : 2;
      var data = { need: 'direct_ok', direct: changes.direct };
      if (dusers.length) data.direct_users = dusers;
      if (changes.direct.length) {
        return refuse(409, 'direct_ok', L(n + [' устройство пойдёт', ' устройства пойдут', ' устройств пойдут'][ru] + ' мимо выходов — подтвердите.',
          n + (n === 1 ? ' device will go' : ' devices will go') + ' past the exits — confirm.'), data);
      }
      return refuse(409, 'direct_ok', n === 1 ? L('Устройства пользователя «' + dusers[0].name + '» пойдут мимо выходов — подтвердите.',
        'The devices of the user «' + dusers[0].name + '» will go past the exits — confirm.') :
        L('Устройства ' + n + (ru === 0 ? ' пользователя' : ' пользователей') + ' пойдут мимо выходов — подтвердите.',
          'The devices of ' + n + ' users will go past the exits — confirm.'), data);
    }
    return json(200, Object.assign({ ok: true, changes: changes, warnings: [] }, answer(false, res)));
  }
  function verBad2(cur, b, dry) {
    if (dry) return null;
    if (!b.ver) return refuse(400, 'ver_required', L('Нет ver — обновите страницу.', 'No ver — reload the page.'));
    return b.ver !== cur ? refuse(409, 'object_changed', L('Уже изменили — обновите страницу.', 'It was changed — reload the page.'), { ver: cur }) : null;
  }
  function setPath(level, o, value, tpl) {              // значения «своими» / связь с шаблоном / «как выше» (§6.3)
    var c = level === 'ugroup' ? (o.cfg = isObj(o.cfg) ? o.cfg : {}) : (CFGS[o.id] = CFGS[o.id] || {});
    delete c.path;
    if (tpl) c.path = { tpl: tpl };
    if (level === 'ugroup') { if (value) o.path = clone(value); else delete o.path; return; }
    if (value) { o.route = rt(value.route); o.rules = value.rules; o.ru_via = value.ru_via; } else { o.route = null; delete o.rules; delete o.ru_via; }
  }
  function cfgPut(level, id, b, dry) {
    var extra = extraOf(b, ['section', 'value', 'tpl', 'inherit', 'ver', 'confirm_not_rf', 'orgs', 'direct_ok', 'yes']);
    if (extra) return fieldBad(extra);
    if (b.section !== 'path' && b.section !== 'sub' && b.section !== 'addr') return fieldBad('section');
    var how = ['value', 'tpl', 'inherit'].filter(function (k) { return b[k] !== undefined; });
    if (how.length !== 1) return fieldBad(how[1] || 'value', L('Нужно ровно одно из value, tpl, inherit.', 'Exactly one of value, tpl, inherit.'));
    if (b.inherit !== undefined && b.inherit !== true) return fieldBad('inherit');
    var o = findLevel(level, id);
    if (!o) return goneOf(level, id);
    if (b.section === 'addr') return aPut(level, o, b, dry);
    var cur = b.section === 'path' ? pathVer(level, o) : subVer(level, o);
    var vb = verBad2(cur, b, dry);
    if (vb) return vb;
    if (b.tpl !== undefined) {
      var t = typeof b.tpl === 'string' ? tplOf(b.tpl) : null;
      if (!t) return fieldBad('tpl', L('Шаблона «' + b.tpl + '» нет (встроенный — сначала «Сделать свой»).', 'No template “' + b.tpl + '” (a built-in one — “Make my own” first).'));
      if (!isObj(t.sections) || !isObj(t.sections[b.section])) return fieldBad('tpl', L('В шаблоне «' + t.name + '» нет этого раздела.', 'The template “' + t.name + '” has no such section.'));
    }
    if (b.section === 'path' && b.value !== undefined && pathBad(b.value)) return fieldBad('value');
    if (b.section === 'sub' && b.value !== undefined) {
      if (!isObj(b.value) || !isObj(b.value.own)) return fieldBad('value');
      var rbad = subRecipeBad(b.value.own);
      if (rbad) return rbad;
    }
    return write(devicesOf(level, o), b, dry, function () {
      if (b.section === 'path') { setPath(level, o, b.value, b.tpl); return null; }
      var c = level === 'ugroup' ? (o.cfg = isObj(o.cfg) ? o.cfg : {}) : (CFGS[o.id] = CFGS[o.id] || {});
      if (b.value) c.sub = { own: clone(b.value.own) }; else if (b.tpl) c.sub = { tpl: b.tpl }; else delete c.sub;
      return null;
    }, function (isDry) {
      if (isDry) return { ver: cur };
      var sec = show(level, o)[b.section], out = { level: level, id: o.id, ver: sec.ver };
      out[b.section] = sec;
      return out;
    });
  }
  function unlinkOne(level, o, section) {               // «Отвязать» (§6.3, §10 п. 5): значения остаются «своими», связь снимается
    var tid = linkOf(level, o, section), c = cfgOf(level, o);
    if (section === 'path') {
      var p = level === 'ugroup' ? groupPath(o) : personPath(level, o);
      setPath(level, o, { route: p.route.value, rules: p.ru.value.rules, ru_via: p.ru.value.ru_via }, null);
      return true;
    }
    var t = tsrc(tid, 'sub');
    delete c.sub;                                       // без рецепта (шаблона нет) — ссылка снята, цепочка идёт выше
    if (level === 'user' && t.val) c.sub = { own: clone(t.val) };
    return true;
  }
  function cfgUnlink(level, id, b, dry) {
    var extra = extraOf(b, ['section', 'ver']);
    if (extra) return fieldBad(extra);
    if (b.section !== 'path' && b.section !== 'sub') return fieldBad('section');
    var o = findLevel(level, id);
    if (!o) return goneOf(level, id);
    var cur = b.section === 'path' ? pathVer(level, o) : subVer(level, o);
    var vb = verBad2(cur, b, dry);
    if (vb) return vb;
    if (b.section === 'sub' && level !== 'user') return later('section');   // своего рецепта у устройства и группы нет (Сн7)
    if (!linkOf(level, o, b.section)) return fieldBad('section', L('Этот раздел не связан с шаблоном — отвязывать нечего.', 'This section is not linked with a template — nothing to unlink.'));
    return write(devicesOf(level, o), b, dry, function () { unlinkOne(level, o, b.section); return null; }, function (isDry) {
      if (isDry) return { ver: cur };
      var sec = show(level, o)[b.section], out = { level: level, id: o.id, ver: sec.ver };
      out[b.section] = sec;
      return out;
    });
  }
  function issuedOf(tid) {                              // «Кому выдан»: уровни со связью с шаблоном
    var out = [], add = function (level, o) {
      var secs = ['path', 'sub'].filter(function (s) { return linkOf(level, o, s) === tid; });
      if (secs.length) out.push({ level: level, id: o.id, name: o.name, sections: secs });
    };
    groups.forEach(function (g) { add('ugroup', g); });
    (db().users || []).forEach(function (u) { add('user', u); });
    (db().devices || []).forEach(function (d) { add('device', d); });
    return out;
  }
  function tplJson(t) {
    var b = /^b-/.test(t.id);
    return { id: t.id, name: t.name, from_builtin: b ? null : (t.from_builtin || null), sections: clone(t.sections || {}), ver: ver(t), issued: b ? [] : issuedOf(t.id) };
  }
  function copyName(name) {
    var taken = function (n) { return tpls.some(function (t) { return t.name.toLowerCase() === n.toLowerCase(); }); };
    var base = name + L(' (копия)', ' (copy)'), n = base, i = 2;
    while (taken(n)) { n = name + L(' (копия ' + i + ')', ' (copy ' + i + ')'); i += 1; }
    return n;
  }
  var newTid = function () { var id; do { id = 't-' + ('000000' + Math.floor(Math.random() * 0xffffff).toString(16)).slice(-6); } while (tplOf(id)); return id; };
  function sectionsBad(s) {
    if (!isObj(s)) return fieldBad('sections');
    var extra = extraOf(s, ['path', 'sub']);
    if (extra) return fieldBad('sections.' + extra, L('Раздел «' + extra + '» — в следующих выпусках.', 'The section “' + extra + '” — in later versions.'));
    if (s.path !== undefined && pathBad(s.path)) return fieldBad('sections.path');
    if (s.sub !== undefined && !(isObj(s.sub) && Array.isArray(s.sub.rows))) return fieldBad('sections.sub');
    return null;
  }
  function tplNameBad(name, self) {
    if (typeof name !== 'string' || !name.trim() || name.length > 40) return refuse(400, 'field', L('Имя шаблона — от 1 до 40 знаков.', 'A template name is 1 to 40 characters.'), { field: 'name' });
    if (tpls.some(function (t) { return t.id !== self && t.name.toLowerCase() === name.trim().toLowerCase(); })) return refuse(400, 'template_name_taken', L('Шаблон «' + name + '» уже есть — выберите другое имя.', 'The template “' + name + '” exists — choose another name.'));
    return null;
  }
  function tplAdd(b) {
    if (tpls.length >= TPL_MAX) return refuse(400, 'template_limit', L('Шаблонов уже ' + TPL_MAX + ' — удалите ненужный.', TPL_MAX + ' templates already — delete one.'));
    if (b.from_builtin !== undefined) {
      var bt = builtinOf(b.from_builtin);
      if (!bt || Object.keys(b).length !== 1) return fieldBad('from_builtin');
      var cp = { id: newTid(), name: copyName(bt.name), from_builtin: bt.id, sections: clone(bt.sections) };
      tpls.push(cp);
      return json(200, { ok: true, template: tplJson(cp) });
    }
    var extra = extraOf(b, ['name', 'sections']);
    if (extra) return fieldBad(extra);
    var bad = tplNameBad(b.name, null) || sectionsBad(b.sections || {});
    if (bad) return bad;
    var t = { id: newTid(), name: b.name.trim(), from_builtin: null, sections: clone(b.sections || {}) };
    tpls.push(t);
    return json(200, { ok: true, template: tplJson(t) });
  }
  // устройства, у которых что-то зависит от шаблона: связанные уровни (группа — все устройства участников)
  function linkedDevices(tid) {
    var out = [];
    issuedOf(tid).forEach(function (x) { devicesOf(x.level, findLevel(x.level, x.id)).forEach(function (d) { if (out.indexOf(d) < 0) out.push(d); }); });
    return out;
  }
  function tplPut(t, b, dry) {
    var extra = extraOf(b, ['ver', 'name', 'sections', 'confirm_not_rf', 'orgs', 'direct_ok']);
    if (extra) return fieldBad(extra);
    if (b.name === undefined && b.sections === undefined) return fieldBad('sections', L('Нет поля «sections».', 'No field “sections”.'));
    var cur = ver(t), vb = verBad2(cur, b, dry) || (b.name !== undefined ? tplNameBad(b.name, t.id) : null) || (b.sections !== undefined ? sectionsBad(b.sections) : null);
    if (vb) return vb;
    return write(linkedDevices(t.id), b, dry, function () {
      var x = tplOf(t.id);
      if (b.name !== undefined) x.name = b.name.trim();
      if (b.sections !== undefined) x.sections = clone(b.sections);
      return null;
    }, function (isDry) { return isDry ? { ver: cur } : { template: tplJson(tplOf(t.id)), ver: ver(tplOf(t.id)) }; });
  }
  function tplDel(t, b, dry) {
    var extra = extraOf(b, ['ver', 'outcome', 'confirm_not_rf', 'orgs', 'direct_ok']);
    if (extra) return fieldBad(extra);
    if (b.outcome !== undefined && b.outcome !== 'unlink' && b.outcome !== 'inherit') return fieldBad('outcome');
    var cur = ver(t), vb = verBad2(cur, b, dry);
    if (vb) return vb;
    var rows = issuedOf(t.id);
    if (rows.length && !b.outcome) return refuse(409, 'need', L('Шаблон «' + t.name + '» выдан (' + rows.length + ') — выберите, что станет у связанных.', 'The template “' + t.name + '” is given (' + rows.length + ') — choose what the linked get.'), { need: 'outcome', issued: rows, ver: cur });
    var went = [];
    return write(linkedDevices(t.id), b, dry, function () {
      rows.forEach(function (x) {
        var o = findLevel(x.level, x.id);
        x.sections.forEach(function (s) {
          if (b.outcome === 'unlink') { if (s === 'sub' && x.level !== 'user') { delete cfgOf(x.level, o).sub; went.push({ level: x.level, id: x.id, name: x.name }); } else unlinkOne(x.level, o, s); }
          else if (s === 'path') setPath(x.level, o, null, null);
          else delete cfgOf(x.level, o).sub;
        });
      });
      tpls = tpls.filter(function (q) { return q.id !== t.id; });
      return null;
    }, function (isDry) {
      var base = { issued: rows, sub_inherit: went };
      return isDry ? Object.assign({ ver: cur }, base) : Object.assign({ template: { id: t.id, name: t.name } }, base);
    });
  }
  var TARGET = /^(user:u-[0-9a-f]{8}|device:d-[0-9a-f]{8}|ugroup:ug-[0-9a-f]{6})$/;
  function issueVer(t, targets) {
    return ver({ tpl: ver(t), targets: targets.map(function (x) { var o = findLevel(x[0], x[1]); return [x[0], x[1], o ? pathVer(x[0], o) : null, o ? subVer(x[0], o) : null]; })
      .sort(function (a, b) { return (a[0] + a[1]) < (b[0] + b[1]) ? -1 : 1; }) });
  }
  function tplIssue(t, b, dry) {                        // «Выдать» (§7.1, §10 п. 3, п. 9): связь со всеми разделами шаблона
    var extra = extraOf(b, ['targets', 'grant', 'ver', 'confirm_not_rf', 'orgs', 'direct_ok']);
    if (extra) return fieldBad(extra);
    if (!Array.isArray(b.targets) || !b.targets.length || b.targets.some(function (x) { return !TARGET.test(String(x)); })) return fieldBad('targets');
    var targets = b.targets.map(function (x) { var i = x.indexOf(':'); return [x.slice(0, i), x.slice(i + 1)]; });
    var gone = targets.filter(function (x) { return !findLevel(x[0], x[1]); })[0];
    if (gone) return goneOf(gone[0], gone[1]);
    var grant = b.grant === undefined ? [] : b.grant, inb = db().inbounds || {};
    if (!Array.isArray(grant) || grant.some(function (k) { return typeof k !== 'string' || !inb[k]; })) return fieldBad('grant');
    var miss = grant.filter(function (k) { return !inb[k].installed; })[0];
    if (miss) return refuse(409, 'not_installed', L('Протокол ' + (inb[miss].title || miss) + ' не установлен на узле — сначала установите его в «Протоколах».', 'The protocol ' + (inb[miss].title || miss) + ' is not installed on the node — install it in “Protocols” first.'), { field: 'grant', kind: miss });
    var copy = /^b-/.test(t.id), cur = issueVer(t, targets), vb = verBad2(cur, b, dry);
    if (vb) return vb;
    var devs = [], name = copy ? copyName(t.name) : t.name, use = null;
    targets.forEach(function (x) { devicesOf(x[0], findLevel(x[0], x[1])).forEach(function (d) { if (devs.indexOf(d) < 0) devs.push(d); }); });
    return write(devs, b, dry, function () {
      use = copy ? { id: newTid(), name: name, from_builtin: t.id, sections: clone(t.sections) } : tplOf(t.id);
      if (copy) tpls.push(use);
      targets.forEach(function (x) {
        var o = findLevel(x[0], x[1]), c = x[0] === 'ugroup' ? (o.cfg = isObj(o.cfg) ? o.cfg : {}) : (CFGS[o.id] = CFGS[o.id] || {});
        if (isObj(use.sections.path)) setPath(x[0], o, null, use.id);
        if (isObj(use.sections.sub)) c.sub = { tpl: use.id };
      });
      devs.forEach(function (d) { grant.forEach(function (k) { if ((d.access || []).indexOf(k) < 0) d.access = (d.access || []).concat([k]); }); });
      return null;
    }, function (isDry) {
      return isDry ? { ver: cur, copy: copy, template: { id: copy ? null : t.id, name: name } } : { template: { id: use.id, name: use.name }, copy: copy, ver: ver(use) };
    });
  }
  function templates(u, path, method, init, dry) {
    var m = /^\/api\/gw\/templates(?:\/(t-[0-9a-f]{6}|b-[a-z0-9-]{1,32}))?(\/issue)?$/.exec(path);
    if (!m) return null;
    var id = m[1] || null, b = bodyOf(init);
    if (!id && !m[2] && method === 'GET') return json(200, { items: tpls.map(tplJson), builtin: BUILTIN.map(tplJson), max: TPL_MAX });
    if (!id && !m[2] && method === 'POST') return tplAdd(b);
    if (!id) return null;
    var t = /^b-/.test(id) ? builtinOf(id) : tplOf(id);
    var builtinWrite = /^b-/.test(id) && !m[2] && method !== 'GET';
    if (builtinWrite) return null;                      // встроенный не правится: такого пути нет, как у сервера
    if (!t) return refuse(404, 'gone', L('Шаблона уже нет — обновите страницу.', 'The template is gone — reload the page.'), { template: id });
    if (m[2]) return method === 'POST' ? tplIssue(t, b, dry) : null;
    if (method === 'GET') return json(200, tplJson(t));
    if (method === 'PUT') return tplPut(t, b, dry);
    if (method === 'DELETE') return tplDel(t, b, dry);
    return null;
  }


  // ── v3.3.7.17 Ш7б: адрес выдачи уровней и адреса строк подписки (шапка файла) ─────────────────────────────────────
  var AQ = new URLSearchParams(location.search), AMIP = /^give(dns)?$/.test(AQ.get('adr') || '');
  var AEL = AMIP ? [{ n: 1, fam: 4, ip: '192.0.2.10', host: true }, { n: 2, fam: 4, ip: '192.0.2.20' }, { n: 3, fam: 4, ip: '192.0.2.30' }, { n: 4, fam: 6, ip: '2001:db8:10::5' }]
    : [{ n: null, fam: 4, ip: '203.0.113.5', host: true }];
  var AREG = AMIP ? { 1: 4, 2: 4, 3: 4, 4: 6, 5: 4 } : {};
  var AMIX = { 'u-1a2b3c4d': 2, 'u-5e6f7a8b': 1 };           // микс: «Мама» — адрес 2, «Папа» — адрес 1 (доска)
  if (AMIP) {
    CFGS['u-5e6f7a8b'] = Object.assign(CFGS['u-5e6f7a8b'] || {}, { addr: { pin: 'n:5' } });
    CFGS['u-1a2b3c4d'] = Object.assign(CFGS['u-1a2b3c4d'] || {}, { sub: { own: { v: 1, title: L('Семья', 'Family'), rows: [{ kind: 'vless', addr: 'main' },
      { kind: 'vless', addr: 'n:2' }, { kind: 'awg3', addr: 'main' }, { kind: 'hy2', addr: 'all' }] } } });
    var aPhone = byId(db().devices, 'd-7ae67ae0'), aHy2 = (db().inbounds || {}).hy2;
    if (aPhone && aPhone.access.indexOf('hy2') < 0) aPhone.access.push('hy2');
    if (aHy2) { aHy2.installed = true; aHy2.enabled = true; }
  }
  var aTok = /^(n:[1-9][0-9]{0,3}|host)$/;
  var aNum = function (tok) { return /^n:/.test(String(tok)) ? Number(String(tok).slice(2)) : 0; };
  var aHost = function () { return AEL.filter(function (e) { return e.host; })[0]; };
  var aGiven = function (n, dev) { return AEL.filter(function (e) { return e.n === n && (e.fam === 4 || dev); })[0] || null; };
  var aV6 = function () { return AEL.filter(function (e) { return e.fam === 6; })[0] || null; };
  var aOwn = function (level, o) { var c = cfgOf(level, o).addr; return isObj(c) ? c : {}; };
  function aChain(level, o) {
    var user = level === 'device' ? byId(db().users, o.user) : level === 'user' ? o : null, g = user ? groupOf(user.id) : null, out = [[level, o]];
    if (level === 'device' && user) out.push(['user', user]);
    if (g && level !== 'ugroup') out.push(['ugroup', g]);
    return out;
  }
  function aActs(tok, level) { return tok === 'host' || !!aGiven(aNum(tok), level === 'device'); }
  function aCard(level, o) {                            // как cfg._addr_card
    var pin = null, v6 = null, broken = null;
    aChain(level, o).forEach(function (x) {
      var own = aOwn(x[0], x[1]);
      if (!pin && own.pin) {
        if (aActs(own.pin, x[0])) pin = fld(own.pin, 'own', [lv(x[0], x[1])]);
        else if (!broken) broken = { why: 'pin_off', level: x[0], id: x[1].id, n: aNum(own.pin) };
      }
      if (!v6 && own.v6) v6 = fld(own.v6, 'own', [lv(x[0], x[1])]);
    });
    pin = pin || fld(null, 'default', SERVER());
    pin.broken = broken;
    v6 = v6 || fld(AMIP ? 'on' : 'off', 'default', SERVER());
    [pin, v6].forEach(function (f) { if (f.from[0].level === 'ugroup' && level !== 'ugroup') f.src = 'ugroup'; });
    var out = { pin: pin, v6: v6 };
    if (level === 'device') { var e = aEndpoint(o); out.now = { n: e.el.n, fam: e.el.fam, by: e.by }; }
    return out;
  }
  function aEndpoint(d) {                               // как give.endpoint: закрепление, которое действует, иначе микс
    var tok = null;
    aChain('device', d).forEach(function (x) { var own = aOwn(x[0], x[1]); if (!tok && own.pin && aActs(own.pin, x[0])) tok = own.pin; });
    if (tok === 'host') return { el: aHost(), by: 'host' };
    if (tok) return { el: aGiven(aNum(tok), true), by: 'pin' };
    var n = AMIX[d.user], v4 = AEL.filter(function (e) { return e.fam === 4; });
    if (!AMIP) return { el: aHost(), by: 'host' };
    if (!n) { var h = 0; String(d.user).split('').forEach(function (ch) { h = (h * 31 + ch.charCodeAt(0)) >>> 0; }); return { el: v4[h % v4.length], by: 'mix' }; }
    return { el: aGiven(n, false) || aHost(), by: 'mix' };
  }
  var aVer = function (level, o) { return ver({ cfg_addr: cfgOf(level, o).addr || null, lv: level }); };
  var aT = function (k, n) {
    var w = { pin_none: ['Адрес ' + n + ' не выдаётся — выберите из выдаваемых.', 'Address ' + n + ' is not handed out — pick a handed-out one.'],
      pin6_level: ['IPv6 закрепляется только у устройства.', 'IPv6 can be pinned to a device only.'],
      pin6: ['Устройство без IPv6 не подключится', 'A device without IPv6 will not connect'], confirm: ['Нужно подтверждение: ', 'A confirmation is needed: '] }[k];
    return L(w[0], w[1]);
  };
  function aPut(level, o, b, dry) {                     // PUT cfg {section: "addr"}
    var cur = aVer(level, o), vb = verBad2(cur, b, dry);
    if (vb) return vb;
    if (b.tpl !== undefined) return fieldBad('tpl', L('Раздел «Адрес» в шаблоне — в следующих выпусках.', 'The section “Address” in a template — in later versions.'));
    var v = b.value, conf = [];
    if (b.inherit === undefined) {
      if (!isObj(v) || !Object.keys(v).length || Object.keys(v).some(function (k) { return k !== 'pin' && k !== 'v6'; })) return fieldBad('value');
      if (v.pin !== undefined && v.pin !== null && !aTok.test(String(v.pin))) return fieldBad('pin');
      if (v.v6 !== undefined && v.v6 !== null && v.v6 !== 'on' && v.v6 !== 'off') return fieldBad('v6');
      if (v.pin && v.pin !== 'host') {
        var e = aGiven(aNum(v.pin), true);
        if (!e) return refuse(400, 'field', aT('pin_none', aNum(v.pin)), { field: 'pin', reason: 'pin_none' });
        if (e.fam === 6 && level !== 'device') return refuse(400, 'field', aT('pin6_level'), { field: 'pin', reason: 'pin6_level' });
        if (e.fam === 6) conf.push(aT('pin6'));
      }
    }
    if (conf.length && !dry && b.yes !== true) return refuse(409, 'conflict', aT('confirm') + conf.join('; '), { reason: 'confirm', need: 'confirm', consequences: conf });
    var devs = devicesOf(level, o), before = {}, moved = [];
    devs.forEach(function (d) { before[d.id] = aEndpoint(d).el; });
    return write(devs, b, dry, function () {
      var c = level === 'ugroup' ? (o.cfg = isObj(o.cfg) ? o.cfg : {}) : (CFGS[o.id] = CFGS[o.id] || {});
      if (b.inherit) delete c.addr;
      else {
        var a = isObj(c.addr) ? clone(c.addr) : {};
        Object.keys(v).forEach(function (k) { if (v[k] === null) delete a[k]; else a[k] = v[k]; });
        if (Object.keys(a).length) c.addr = a; else delete c.addr;
      }
      devs.forEach(function (d) { var x = aEndpoint(d).el; if (x !== before[d.id]) moved.push(Object.assign(who(d), { before: { n: before[d.id].n, fam: before[d.id].fam }, after: { n: x.n, fam: x.fam } })); });
      return null;
    }, function (isDry) {
      var extra = { addr: moved, reissue: [] };
      if (isDry) return { ver: cur, confirm: conf, changes: Object.assign({ path: [], direct: [], block: [], sub: [], grant: [] }, extra) };
      return { level: level, id: o.id, addr: Object.assign(aCard(level, o), { ver: aVer(level, o) }), ver: aVer(level, o) };
    });
  }
  // строки рецепта устройства по адресам (как give.lines): [{el, why}]
  function aLines(d, tok) {
    var ep = aEndpoint(d), n = aNum(tok);
    if (tok === 'host' || tok === 'domain') return [{ el: aHost(), by: 'host', why: null }];
    if (tok === 'ip') return [{ el: ep.el, by: ep.by, why: null }];
    if (n) { var e = aGiven(n, true); return e ? [{ el: e, by: null, why: null }] : [{ el: ep.el, by: ep.by, why: AREG[n] ? 'addr_off' : 'addr_none', n: n }]; }
    if (tok === 'all') return AEL.filter(function (e) { return e.fam === 4 || AMIP; }).map(function (e) { return { el: e, by: e.host ? 'host' : null, why: null }; });
    if (tok === 'v6') { var x = aV6(); return x ? [{ el: x, by: null, why: null }] : [{ el: ep.el, by: ep.by, why: 'no_v6' }]; }
    return [{ el: ep.el, by: ep.by, why: null }];
  }
  var aWhy = function (why, n, same) {
    var w = { addr_off: ['адрес ' + n + ' не выдаётся — строка на адресе по выдаче', 'address ' + n + ' is not handed out — the row uses the handed-out address'],
      addr_none: ['адреса ' + n + ' нет — строка на адресе по выдаче', 'there is no address ' + n + ' — the row uses the handed-out address'],
      no_v6: ['IPv6 не выдаётся — строки IPv6 нет', 'no IPv6 is handed out — no IPv6 row'], same_line: ['совпадает со строкой ' + same, 'same as row ' + same] }[why];
    return w ? L(w[0], w[1]) : '';
  };

  // «Как увидит приложение» (Ф9, натяжка АБ): GET /api/gw/users/<id>/sub/plan — по виду как userpage.sub_plan: строки
  // устройства — по рецепту, что ему действует (subOf), причина строки — off (вход не установлен или выключен) или
  // no_access; без строк рецепта — строки по доступу «как без рецепта» (fallback); имя строки — как у приложения,
  // строки IPv6 — после всех строк. Ключей и ссылок нет.
  var SUB_ORDER = ['vless', 'hy2', 'awg3', 'awg2', 'awg1', 'wg'];
  var SUB_TITLE = { vless: 'VLESS', hy2: 'Hysteria2', awg3: 'AmneziaWG 3.1', awg2: 'AmneziaWG 2.0', awg1: 'AmneziaWG 1.5', wg: 'WireGuard' };
  var SUB_ADDR_TOK = /^(main|host|all|v6|domain|ip|n:[1-9][0-9]{0,3})$/;
  var SUB_ADDR_MODES = ['auto', 'domain', 'ip'];
  function subRecipeBad(rec) {
    if (!isObj(rec)) return fieldBad('sub');
    var extra = extraOf(rec, ['v', 'title', 'rows', 'clean_names', 'prefix', 'addr_mode']);
    if (extra) return fieldBad('sub');
    if (rec.v !== undefined && rec.v !== 1 && rec.v !== 2) return fieldBad('sub');
    var hasTitle = typeof rec.title === 'string' && rec.title.trim().length > 0;
    if (rec.title !== undefined && rec.title !== null && (typeof rec.title !== 'string' || rec.title.trim().length > 64)) return fieldBad('sub.title');
    if (rec.clean_names !== undefined && rec.clean_names !== null && typeof rec.clean_names !== 'boolean') return fieldBad('sub.clean_names');
    var hasPrefix = typeof rec.prefix === 'string' && rec.prefix.trim().length > 0;
    if (rec.prefix !== undefined && rec.prefix !== null && (typeof rec.prefix !== 'string' || rec.prefix.trim().length > 32)) return fieldBad('sub.prefix');
    if (rec.addr_mode !== undefined && rec.addr_mode !== null && SUB_ADDR_MODES.indexOf(rec.addr_mode) < 0) return fieldBad('sub.addr_mode');
    var rows = rec.rows === undefined ? [] : rec.rows;
    if (!Array.isArray(rows) || rows.length > 12) return fieldBad('sub.rows');
    var seen = {};
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (!isObj(r) || SUB_ORDER.indexOf(r.kind) < 0) return fieldBad('sub.rows');
      var rext = extraOf(r, ['kind', 'addr', 'name']);
      if (rext) return fieldBad('sub.rows');
      var tok = r.addr === undefined ? 'main' : r.addr;
      if (typeof tok !== 'string' || !SUB_ADDR_TOK.test(tok)) return fieldBad('sub.rows');
      if (r.name !== undefined && r.name !== null && (typeof r.name !== 'string' || r.name.trim().length > 64)) return fieldBad('sub.rows');
      var rk = r.kind + '@' + tok;
      if (seen[rk]) return fieldBad('sub.rows');
      seen[rk] = 1;
    }
    if (!rows.length && !hasTitle && rec.clean_names === undefined && !hasPrefix && !rec.addr_mode) return fieldBad('sub');
    return null;
  }
  function renderMockRowName(pat, vals) {
    var s = String(pat || '').replace(/\{(device|user|protocol|brand)\}/g, function (_, k) { return String((vals && vals[k]) || ''); });
    s = s.replace(/\s+/g, ' ').trim();
    return s.length > 96 ? s.slice(0, 96).trim() : s;
  }
  function subWhy(why) {
    var w = { off: ['протокол выключен', 'protocol is off'], no_access: ['нет доступа к протоколу', 'no access to the protocol'],
      not_ready: ['ключ ещё не готов', 'key is not ready yet'], next_version: ['строка следующей версии', 'a line of a later version'],
      duplicate: ['протокол уже есть выше', 'the protocol is already above'], bad_row: ['строка испорчена', 'the line is damaged'],
      no_rows: ['на этом уровне нет действующих строк — строки взяты с уровня выше', 'no acting lines at this level — the lines come from the level above'],
      no_tpl: ['шаблона уже нет', 'the template is gone'], no_section: ['в шаблоне нет раздела «Подписка»', 'the template has no «Subscription» section'] }[why];
    return w ? L(w[0], w[1]) : String(why || '');
  }
  function subUsable(d, kind) {
    var ib = (db().inbounds || {})[kind];
    if (!ib || !ib.installed || ib.enabled === false) return 'off';
    return (d.access || []).indexOf(kind) < 0 ? 'no_access' : null;
  }
  function buildSubPlan(u, devs, top, brand) {
    var body = [], twins = [], out = [];
    devs.forEach(function (d) {
      var eff = subOf('device', d), v = isObj(eff.value) ? eff.value : {}, rec = Array.isArray(v.rows) ? v.rows : [], seen = [], rows = [];
      var cleanNames = v.clean_names === true, prefix = typeof v.prefix === 'string' && v.prefix.trim() ? v.prefix.trim() : '';
      var addrMode = typeof v.addr_mode === 'string' && SUB_ADDR_MODES.indexOf(v.addr_mode) >= 0 ? v.addr_mode : 'auto';
      rec.forEach(function (r) {
        var tok = isObj(r) && typeof r.addr === 'string' ? r.addr : 'main', key = isObj(r) ? r.kind + '@' + tok : '';
        var rn = isObj(r) && typeof r.name === 'string' && r.name.trim() ? r.name.trim() : '';
        if (isObj(r) && SUB_ORDER.indexOf(r.kind) >= 0 && seen.indexOf(key) < 0 && rows.length < 12) { seen.push(key); rows.push({ n: rows.length + 1, kind: r.kind, addr: tok, name: rn, why: subUsable(d, r.kind), same: null, notes: [] }); }
      });
      var fallback = !rows.length;
      if (fallback) rows = SUB_ORDER.filter(function (k) { return !subUsable(d, k); }).map(function (k, i) { return { n: i + 1, kind: k, addr: 'main', name: '', why: null, same: null, notes: [] }; });
      var mine = [];                                     // [{key, line, row}] — отбор повторов по протоколу и адресу
      rows.forEach(function (r) {
        if (r.why) return;
        var got = 0, tok = r.addr === 'main' && addrMode !== 'auto' ? addrMode : r.addr, how = /^n:/.test(tok) ? 'n' : tok;
        aLines(d, tok).forEach(function (x) {
          if (x.why) r.notes.push({ why: x.why, n: x.n || null, text: aWhy(x.why, x.n) });
          var key = r.kind + '|' + x.el.ip, dup = mine.filter(function (y) { return y.key === key; })[0];
          if (dup) { if (!r.same) r.same = dup.row.n; return; }
          var add = (how === 'n' || how === 'all') && !x.why && !x.el.host && x.el.n ? ' · ' + L('адрес ', 'address ') + x.el.n : how === 'v6' && !x.why ? ' · IPv6' : '';
          var baseName = r.name ? renderMockRowName(r.name, { device: d.name, user: u.name, protocol: SUB_TITLE[r.kind], brand: brand }) :
            cleanNames ? (prefix ? prefix + ' · ' : '') + SUB_TITLE[r.kind] :
            (prefix || brand) + ' · ' + SUB_TITLE[r.kind] + ' · ' + d.name;
          var line = { device: d.id, kind: r.kind, inbound: SUB_TITLE[r.kind], name: baseName + add, ipv6: x.el.fam === 6,
            addr: { how: how, n: x.el.n, fam: x.el.fam, ip: x.el.ip, host: null, by: x.by, why: x.why, same: null } };
          mine.push({ key: key, line: line, row: r });
          body.push(line);
          got += 1;
        });
        if (!got) { r.why = 'same_line'; }
        var v6 = aV6();
        if (v6 && (how === 'main' || how === 'host' || how === 'domain' || how === 'ip' || (how === 'n' && aGiven(aNum(tok), true) && aGiven(aNum(tok), true).fam === 4)) && !twins.some(function (t) { return t.device === d.id && t.kind === r.kind; })) {
          var twinBase = r.name ? renderMockRowName(r.name, { device: d.name, user: u.name, protocol: SUB_TITLE[r.kind], brand: brand }) :
            cleanNames ? (prefix ? prefix + ' · ' : '') + SUB_TITLE[r.kind] :
            (prefix || brand) + ' · ' + SUB_TITLE[r.kind] + ' · ' + d.name;
          twins.push({ device: d.id, kind: r.kind, inbound: SUB_TITLE[r.kind], name: twinBase + ' · IPv6', ipv6: true,
            addr: { how: 'twin', n: v6.n, fam: 6, ip: v6.ip, host: null, by: null, why: null, same: null } });
        }
        if (!AMIP && !v6) twins.push({ device: d.id, kind: r.kind, inbound: SUB_TITLE[r.kind], name: (cleanNames ? (prefix ? prefix + ' · ' : '') + SUB_TITLE[r.kind] : (prefix || brand) + ' · ' + SUB_TITLE[r.kind] + ' · ' + d.name) + ' · IPv6', ipv6: true });
      });
      out.push({ id: d.id, name: d.name, src: eff.src, tpl: eff.tpl, from: eff.from, fallback: fallback,
        skipped: (eff.skipped || []).map(function (x) { return Object.assign({}, x, { text: subWhy(x.why) }); }),
        rows: rows.map(function (r) {
          return { n: r.n, kind: r.kind, inbound: SUB_TITLE[r.kind], addr: r.addr, ok: !r.why, why: r.why, same: r.same,
            text: r.why === 'same_line' ? aWhy('same_line', null, r.same) : r.why ? subWhy(r.why) : '', notes: r.notes };
        }) });
    });
    return { lines: body.concat(twins), devices: out };
  }
  function subPlan(u) {                                 // как userpage.sub_plan: строки по адресам, повторы — до имён
    var on = u.enabled !== false, devs = on ? (db().devices || []).filter(function (d) { return d.user === u.id; }) : [];
    var top = subOf('user', u), brand = 'goKaskad K-3', built = buildSubPlan(u, devs, top, brand);
    return { ok: true, user: { id: u.id, name: u.name, enabled: on }, title: (top.title && top.title.value) || brand + ' · ' + u.name,
      recipe: clone(top.value), lines: built.lines, devices: built.devices };
  }
  // q15 / Ф9б: standalone per-device subscription status & plan
  var DEV_SUBS = {}, devSubSeq = 1;
  function devSubDoc(d) {
    var u = byId(db().users, d.user) || { id: d.user, name: '', enabled: false };
    var uOn = u.enabled !== false, dOn = d.enabled !== false, active = uOn && dOn;
    var tok = DEV_SUBS[d.id] || null;
    var path = tok ? '/s/d/' + tok : null;
    var url = tok ? 'https://demo.example.com' + path : null;
    var usable = active ? SUB_ORDER.filter(function (k) { return !subUsable(d, k); }) : [];
    return {
      ok: true,
      device: { id: d.id, name: d.name, user: u.id, enabled: dOn },
      user: { id: u.id, name: u.name, enabled: uOn },
      enabled: !!tok,
      path: path,
      url: url,
      public: true,
      note: '',
      devices: usable.length ? 1 : 0,
      empty_note: usable.length ? '' : L('Нет активных протоколов для этого устройства.', 'No active protocols for this device.'),
      interval: 12,
      qr: false,
      qr_note: '',
      carries: usable,
      apps: []
    };
  }
  function devSubPost(d, b) {
    var act = b && b.action;
    if (act !== 'enable' && act !== 'rotate' && act !== 'disable') return fieldBad('action');
    if (act === 'disable') delete DEV_SUBS[d.id];
    else if (act === 'rotate' || !DEV_SUBS[d.id]) DEV_SUBS[d.id] = 'dsub-' + d.id.slice(2) + '-' + (devSubSeq++);
    return json(200, devSubDoc(d));
  }
  function devSubPlan(d) {
    var u = byId(db().users, d.user) || { id: d.user, name: '', enabled: false };
    var uOn = u.enabled !== false, dOn = d.enabled !== false, active = uOn && dOn;
    var top = subOf('device', d), brand = 'goKaskad K-3', built = buildSubPlan(u, active ? [d] : [], top, brand);
    return { ok: true, device: { id: d.id, name: d.name, user: u.id, enabled: active },
      user: { id: u.id, name: u.name, enabled: uOn },
      title: (top.title && top.title.value) || brand + ' · ' + d.name,
      recipe: clone(top.value), lines: built.lines, devices: built.devices };
  }
  // v3.3.7.17 К2: адрес строки в ответе выдачи ({n, fam, by}) и пометка host «адрес в настройках сменился» (сцена adr=give:
  // у «Телефона Мамы» AmneziaWG 3.1 выдан на адрес для клиентов, выдача — адрес 2)
  // ответ base — Response или объект dev-mock-en.js ({ok, status, json(), text()} без clone): тело читается один раз,
  // ответ — новый (json); fn(j) правит тело на месте
  function aJson(r, fn) {
    if (!r || !r.ok || typeof r.json !== 'function') return r;
    return Promise.resolve(r.json()).then(function (j) { if (isObj(j)) fn(j); return json(r.status || 200, j); }, function () { return r; });
  }
  function aIssue(url, init, devId) {
    return base(url, init).then(function (r) {
      return aJson(r, function (j) {
        var d = byId(db().devices, devId);
        if (!d) return;
        var e = aEndpoint(d), cert = j.kind === 'ikev2' || j.kind === 'sstp';
        j.addr = cert ? { n: aHost().n, fam: 4, by: 'host' } : { n: e.el.n, fam: e.el.fam, by: e.by };
      });
    });
  }
  function aReissue(url, init) {
    return base(url, init).then(function (r) {
      if (!AMIP) return r;
      return aJson(r, function (j) {
        var rs = isObj(j.reissue) ? j.reissue : (j.reissue = {}), k = rs.awg3 = isObj(rs.awg3) ? rs.awg3 : { title: 'AmneziaWG 3.1', hard: [], soft: [] };
        if (!(k.soft || []).some(function (x) { return x.id === 'd-7ae67ae0'; })) (k.soft = k.soft || []).push({ id: 'd-7ae67ae0', name: L('Телефон Мамы', 'Mom’s phone'), what: ['host'] });
      });
    });
  }
  M.fetch = function (url, init) {
    var u = new URL(String(url), location.href), path = u.pathname.replace(/^.*?\/api\//, '/api/'), method = ((init && init.method) || 'GET').toUpperCase();
    var dry = u.searchParams.get('dry') === '1';
    var mp = /^\/api\/gw\/ugroups\/(ug-[0-9a-f]{6})\/paths$/.exec(path);
    if (mp && method === 'GET') { var gp = find(mp[1]); return gp ? json(200, paths(gp)) : refuse(404, 'gone', L('Группы уже нет — обновите страницу.', 'The group is gone — reload the page.'), { ugroup: mp[1] }); }
    var mc = /^\/api\/gw\/cfg\/(user|device|ugroup)\/(u-[0-9a-f]{8}|d-[0-9a-f]{8}|ug-[0-9a-f]{6})(\/unlink)?$/.exec(path);
    if (mc && (mc[3] ? method === 'POST' : (method === 'GET' || method === 'PUT'))) {
      var ref = mc[2].indexOf({ user: 'u-', device: 'd-', ugroup: 'ug-' }[mc[1]]) === 0 ? mc[2] : '-';      // чужой префикс — нет такого
      if (mc[3]) return cfgUnlink(mc[1], ref, bodyOf(init), dry);
      if (method === 'PUT') return cfgPut(mc[1], ref, bodyOf(init), dry);
      var obj = findLevel(mc[1], ref);
      return obj ? json(200, show(mc[1], obj)) : goneOf(mc[1], mc[2]);
    }
    var mi = /^\/api\/gw\/devices\/(d-[0-9a-f]{8})\/issue$/.exec(path);
    if (mi && method === 'POST') return aIssue(url, init, mi[1]);
    var mds = /^\/api\/gw\/devices\/(d-[0-9a-f]{8})\/sub(\/plan)?$/.exec(path);
    if (mds) {
      var sd = byId(db().devices, mds[1]);
      if (!sd) return goneOf('device', mds[1]);
      if (mds[2] && method === 'GET') return json(200, devSubPlan(sd));
      if (!mds[2] && method === 'GET') return json(200, devSubDoc(sd));
      if (!mds[2] && method === 'POST') return devSubPost(sd, bodyOf(init));
    }
    if (path === '/api/gw/reissue' && method === 'GET') return aReissue(url, init);
    var ms = /^\/api\/gw\/users\/([A-Za-z0-9_-]{1,40})\/sub\/plan$/.exec(path);
    if (ms && method === 'GET') { var su = byId(db().users, ms[1]); return su ? json(200, subPlan(su)) : refuse(404, 'gone', L('Пользователя уже нет — обновите страницу.', 'The user is gone — reload the page.'), { user: ms[1] }); }
    var mt = templates(u, path, method, init, dry);
    if (mt) return mt;
    var m = /^\/api\/gw\/ugroups(?:\/(ug-[0-9a-f]{6}))?$/.exec(path);
    if (!m) return base(url, init);
    var b = bodyOf(init), id = m[1] || null;
    if (!id && method === 'GET') return json(200, { ok: true, items: groups.map(view), max: 50 });
    if (!id && method === 'POST') {
      var bad = nameBad(b.name, null);
      if (bad) return bad;
      var users = Array.isArray(b.users) ? b.users.filter(function (x) { return typeof x === 'string'; }) : [];
      var mv = moved(users, null);
      if (dry) return json(200, { ok: true, dry: true, moved: mv, changes: NO_CHANGES() });
      take(users, null);
      var nx = { id: 'ug-' + ('000000' + Math.floor(Math.random() * 0xffffff).toString(16)).slice(-6), name: b.name.trim(), users: users };
      groups.push(nx);
      return json(200, { ok: true, ugroup: view(nx), moved: mv, changes: NO_CHANGES(), warnings: [] });
    }
    var x = id ? find(id) : null;
    if (id && !x) return refuse(404, 'gone', L('Группы уже нет — обновите страницу.', 'The group is gone — reload the page.'), { ugroup: id });
    if (x && method === 'GET') return json(200, view(x));
    if (x && method === 'PUT') {
      var vb = verBad(x, b, dry) || (b.name !== undefined ? nameBad(b.name, x.id) : null);
      if (vb) return vb;
      var want = Array.isArray(b.users) ? b.users.slice() : x.users.slice();
      var added = want.filter(function (q) { return x.users.indexOf(q) < 0; }), removed = x.users.filter(function (q) { return want.indexOf(q) < 0; });
      var mv2 = moved(added, x.id);
      if (dry) return json(200, { ok: true, dry: true, ver: ver(x), old_name: x.name, added: added, removed: removed, moved: mv2, changes: NO_CHANGES() });
      take(added, x.id);
      if (b.name !== undefined) x.name = b.name.trim();
      x.users = want;
      return json(200, { ok: true, ugroup: view(x), ver: ver(x), added: added, removed: removed, moved: mv2, changes: NO_CHANGES(), warnings: [] });
    }
    if (x && method === 'DELETE') {
      var vd = verBad(x, b, dry);
      if (vd) return vd;
      if (dry) return json(200, { ok: true, dry: true, ver: ver(x), ugroup: { id: x.id, name: x.name }, users: x.users.slice(), changes: NO_CHANGES() });
      groups = groups.filter(function (q) { return q !== x; });
      return json(200, { ok: true, ugroup: { id: x.id, name: x.name }, users: x.users.slice(), changes: NO_CHANGES(), warnings: [] });
    }
    return base(url, init);
  };
  try {
    var mdb = g.KASKAD_MOCK && typeof g.KASKAD_MOCK.db === 'function' ? g.KASKAD_MOCK.db() : null;
    if (mdb && mdb.notify && mdb.notify.push) {
      ['rules_list_fail', 'rules_rf', 'user_quota', 'user_expire'].forEach(function (k) {
        if (typeof mdb.notify.push[k] !== 'boolean') mdb.notify.push[k] = true;
      });
      if (typeof mdb.notify.hold_delay_min !== 'number') mdb.notify.hold_delay_min = 30;
      if (!mdb.notify.quiet_hours || typeof mdb.notify.quiet_hours !== 'object') {
        mdb.notify.quiet_hours = { enabled: false, start: '23:00', end: '08:00', critical_bypass: true };
      }
    }
  } catch (e) { /* noop */ }
})(typeof window !== 'undefined' ? window : globalThis);
