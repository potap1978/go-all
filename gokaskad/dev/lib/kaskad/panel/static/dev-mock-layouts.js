/* Kaskad v3.3.7.21 — демо «Расстановки выходов» для ?mock=1 (поверх dev-mock.js): как policy_ops.group_layout и
   layout_save / layout_delete сервера (gw/layouts.py), упрощённо — только для проверки вида без сервера (снимки,
   k3_layout_check.mjs, k3_layouts_check.mjs).
   GET /api/gw/policy — встроенные шаблоны (layouts_builtin, layouts_max), свои (policy.layouts), у групп — layout;
   POST /api/gw/groups/<gid>/layout {layout, dry} — предпросмотр (levels, out, merged, no_v6, devices) или запись уровней
   группы; POST /api/gw/layouts, PUT|DELETE /api/gw/layouts/<lid> — свои шаблоны (не больше 12).
   Сцены — параметром адреса lay=:
     v6     «Основная» уже расставлена по «IPv6, затем IPv4» (по умолчанию — своя расстановка, как у обновлённого узла)
     own    есть свой шаблон «Сначала Хельсинки»       err   предпросмотр — 500 («Не удалось посчитать»)
     hold   предпросмотр не отвечает — «Считаем расстановку…»   v6x   выходы по IPv6 у Вены и Токио (уровни IPv6 есть)
     empty  у второй зарубежной группы выходов нет (пустое состояние предпросмотра)
     v6all  все выходы — по IPv6: «Только IPv4» не находит выходов для уровней — «Остальные» (S1, fallback)
     notes  «Основная» по «IPv6, затем IPv4» с заметками сервера: fallback и capped (строки под карточками)
     v6p    «Основная» по «По протоколам» (выходы по IPv6 — как v6x; длинные имена уровней)
   «По соединениям» у «Основной» — devices.per_conn (как policy_ops._layout_devices). */
(function (g) {
  'use strict';
  var M = g.KASKAD_MOCK;
  if (!M || !M.fetch) { return; }
  var Q = new URLSearchParams(location.search);
  var scene = Q.get('lay') || '';
  var base = M.fetch;
  var EN = function () { return typeof document !== 'undefined' && document.documentElement.lang === 'en'; };
  var CLS = ['awg31', 'awg20', 'awg_old', 'wg', 'vless_tls', 'vless_reality', 'vless', 'other'];
  function rl(family, classes, o) { o = o || {}; return { name: '', family: family, classes: classes || [], scope: o.scope || 'all', method: o.method || 'best_rtt', skip: !!o.skip }; }
  var BUILTIN = [
    // владелец 13.11: «IPv6, затем IPv4» — два уровня; прежние шесть по протоколам — v6-proto (как gw/layouts.BUILTIN)
    ['v6-first', [rl('v6'), rl('v4')],
      'IPv6, затем IPv4', 'IPv6, then IPv4', 'Два уровня: сначала все выходы по IPv6, затем все по IPv4.', 'Two levels: every IPv6 exit first, then every IPv4 one.'],
    ['v6-proto', [rl('v6', ['awg31']), rl('v6', ['awg20']), rl('v6', ['vless']), rl('v4', ['awg31']), rl('v4', ['awg20']), rl('v4', ['vless'])],
      'По протоколам', 'By protocol', 'IPv6, затем IPv4; в каждом — по уровню на AWG 3.1, AWG 2.0, VLESS.', 'IPv6 first, then IPv4; in each a level per AWG 3.1, AWG 2.0, VLESS.'],
    ['v4-only', [rl('v6', [], { skip: true }), rl('v4')],
      'Только IPv4', 'IPv4 only', 'Один уровень: все выходы по IPv4; IPv6 — вне уровней.', 'One level: every IPv4 exit; IPv6 ones stay out of the levels.'],
    ['stealth', [rl('any', ['vless_tls']), rl('any', ['vless_reality']), rl('any', ['awg31']), rl('any', ['awg20'])],
      'Скрытность', 'Stealth', 'Первыми — протоколы, которые труднее распознать.', 'The protocols that are hardest to recognise go first.'],
    ['speed', [rl('any')], 'Скорость', 'Speed', 'Все выходы на одном уровне — по лучшему отклику.', 'Every exit on one level, by the best response.'],
    ['by-node', [rl('any', [], { scope: 'each' })], 'По нодам', 'By exit node', 'Каждая нода выхода — свой уровень, по порядку.', 'Each exit node is a level of its own, in order.'],
    ['even', [rl('v6', [], { method: 'even' }), rl('v4', [], { method: 'even' })], 'Равномерно', 'Even', 'Устройства поровну между выходами: IPv6, затем IPv4.', 'Devices spread evenly across the exits: IPv6, then IPv4.']];
  var CLS_T = { awg31: 'AWG 3.1', awg20: 'AWG 2.0', awg_old: 'AWG 1.x', wg: 'WireGuard', vless_tls: 'VLESS TLS', vless_reality: 'VLESS Reality', vless: 'VLESS' };
  var V6X = { 'e-41a19b9cbe': true, 'e-9aa1b2c3d4': true };
  function json(status, doc) { return Promise.resolve(new Response(JSON.stringify(doc), { status: status, headers: { 'Content-Type': 'application/json' } })); }
  function fail(status, text, code, data) { return json(status, Object.assign({ ok: false, error: text, code: code || 3 }, data ? { data: data } : {})); }
  // колонка «Нода» таблицы уровней (13.11) в сценах v6x / v6p: Вена — с ноды с названием, Хельсинки — с ноды без
  // названия (её IPv4), Токио — с ноды только с IPv6; «Новый ключ» — добавлен руками (адрес ключа)
  var NODE_OF = { 'e-41a19b9cbe': { id: 'n-4a5b6c7d', name: 'Австрия', host: '192.0.2.40', tags: ['AT'] },
    'e-7c2d8e0f13': { id: 'n-5b6c7d8e', name: '', host: '192.0.2.41', tags: [] }, 'e-9aa1b2c3d4': { id: 'n-6c7d8e9f', name: '', host: '2001:db8:7::1', tags: [] } };
  function withNodes(doc) {
    if ((scene === 'v6x' || scene === 'v6p') && doc && Array.isArray(doc.exits)) {
      doc.exits.forEach(function (e) {
        if (NODE_OF[e.id] && !e.node) e.node = NODE_OF[e.id];
        if (!e.ip || e.ip === 'name') e.ip = V6X[e.id] ? 'v6' : 'v4';
      });
    }
    return doc;
  }
  function read(path) { return base(path, { method: 'GET', headers: { Accept: 'application/json' } }).then(function (r) { return r.json(); }).then(withNodes); }
  function db() { return M.db(); }
  function polDb() { var d = db(); return d.policy || null; }
  function own() { var p = polDb(); if (p && !Array.isArray(p.layouts)) p.layouts = []; return p ? p.layouts : []; }
  function find(lid) {
    var b = BUILTIN.filter(function (x) { return x[0] === lid; })[0];
    if (b) return { id: b[0], rules: b[1], name: EN() ? b[3] : b[2] };
    return own().filter(function (x) { return x.id === lid; })[0] || null;
  }
  function builtins() { return BUILTIN.map(function (x) { return { id: x[0], name: EN() ? x[3] : x[2], desc: EN() ? x[5] : x[4], rules: x[1], recommended: x[0] === 'v6-first' }; }); }
  // факты выхода по строке GET gw/exits: семейство адреса, класс протокола, нода
  function fam(r) { return scene === 'v6all' || (V6X[r.id] && (scene === 'v6x' || scene === 'v6p')) ? 'v6' : r.ip === 'v6' ? 'v6' : 'v4'; }
  function cls(r) {
    if (r.kind === 'awg') { if (r.wg) return 'wg'; var v = String(r.version || ''); return v.charAt(0) === '3' ? 'awg31' : v === '2.0' ? 'awg20' : 'awg_old'; }
    if (r.kind === 'vless' || r.kind === 'xray') { if (r.proto && r.proto !== 'vless') return 'other'; return r.sec === 'tls' ? 'vless_tls' : r.sec === 'reality' ? 'vless_reality' : 'vless'; }
    return 'other';
  }
  function match(rule, f, first) {
    if (rule.family === 'v6' && f.fam !== 'v6') return false;
    if (rule.family === 'v4' && f.fam === 'v6') return false;
    var c = rule.classes || [];
    if (c.length && c.indexOf(f.cls) < 0 && !(c.indexOf('vless') >= 0 && /^vless/.test(f.cls))) return false;
    if (rule.scope === 'first' && (!f.node || f.node !== first)) return false;
    if (rule.scope === 'each' && !f.node) return false;
    return true;
  }
  function ruleName(r) {
    if (r.name) return r.name;
    var p = [];
    if (r.family === 'v6' || r.family === 'v4') p.push(r.family === 'v6' ? 'IPv6' : 'IPv4');
    var c = (r.classes || []).filter(function (x) { return CLS.indexOf(x) >= 0; });
    if (c.length && c.length < CLS.length) p.push(c.map(function (x) { return CLS_T[x] || (EN() ? 'Other' : 'Другие'); }).join(', '));
    return p.length ? p.join(' · ') : (EN() ? 'All exits' : 'Все выходы');
  }
  // расстановка как layouts.arrange: первое подходящее правило, «Остальные» в конце, пустых уровней нет, не больше 10
  function arrange(grp, tpl, rows) {
    var by = {}; rows.forEach(function (r) { by[r.id] = r; });
    var ids = []; grp.tiers.forEach(function (t) { t.exits.forEach(function (id) { ids.push(id); }); });
    ((grp.layout && grp.layout.out) || []).forEach(function (id) { if (ids.indexOf(id) < 0 && by[id]) ids.push(id); });
    var facts = function (id) { var r = by[id] || {}; return { fam: fam(r), cls: cls(r), node: r.node ? r.node.id : null, label: r.node ? r.node.name : '' }; };
    var order = []; ids.forEach(function (id) { var n = facts(id).node; if (n && order.indexOf(n) < 0) order.push(n); });
    var first = order[0] || null, buckets = {}, keys = [], out = [];
    ids.forEach(function (id) {
      var f = facts(id), k = null;
      for (var i = 0; i < tpl.rules.length; i++) { if (match(tpl.rules[i], f, first)) { k = tpl.rules[i].skip ? 'skip' : i * 100 + (tpl.rules[i].scope === 'each' ? order.indexOf(f.node) : 0); break; } }
      if (k === 'skip') { out.push(id); return; }
      if (k === null) k = tpl.rules.length * 100;
      if (!buckets[k]) { buckets[k] = []; keys.push(k); }
      buckets[k].push(id);
    });
    keys.sort(function (a, b) { return a - b; });
    var levels = keys.map(function (k) {
      var ri = Math.floor(k / 100), r = tpl.rules[ri], ex = buckets[k];
      var name = !r ? (EN() ? 'Others' : 'Остальные') : r.scope === 'each' ? (facts(ex[0]).label || facts(ex[0]).node) : ruleName(r);
      ex = ex.filter(function (id) { return facts(id).fam === 'v6'; }).concat(ex.filter(function (id) { return facts(id).fam !== 'v6'; }));
      return { name: name, method: r ? r.method : 'best_rtt', exits: ex };
    });
    var merged = 0;
    if (levels.length > 10) { var tail = levels.splice(9); merged = tail.length; levels.push({ name: EN() ? 'Others' : 'Остальные', method: tail[0].method, exits: [].concat.apply([], tail.map(function (x) { return x.exits; })) }); }
    var used = {};
    levels.forEach(function (lv, i) {
      var old = grp.tiers.filter(function (t) { return !used[t.id] && t.exits.some(function (id) { return lv.exits.indexOf(id) >= 0; }); })[0];
      var id = old ? old.id : null;
      if (!id) { var n = 1; while (grp.tiers.some(function (t) { return t.id === 't' + n; }) || used['t' + n]) n++; id = 't' + n; }
      used[id] = true; lv.id = id;
    });
    var v6 = tpl.rules.some(function (r) { return r.family === 'v6' && !r.skip; }) && !ids.some(function (id) { return facts(id).fam === 'v6'; });
    // S1: ни один выход не подошёл к уровням — оставленные вне уровней встают на «Остальные» (группа не без выходов)
    var fallback = !levels.length && out.length > 0;
    if (fallback) {
      var old0 = grp.tiers[0];
      levels = [{ id: old0 ? old0.id : 't1', name: EN() ? 'Others' : 'Остальные', method: 'best_rtt', exits: out.filter(function (id) { return facts(id).fam === 'v6'; }).concat(out.filter(function (id) { return facts(id).fam !== 'v6'; })) }];
      out = [];
    }
    return { levels: levels, out: out, merged: merged, no_v6: v6, fallback: fallback, named: 0 };
  }
  function body(init) { try { return JSON.parse((init && init.body) || '{}') || {}; } catch (e) { return {}; } }
  function nameOk(s) { return typeof s === 'string' && s.trim().length > 0 && s.trim().length <= 40; }
  function rulesOk(rs) {
    return Array.isArray(rs) && rs.length >= 1 && rs.length <= 10 && rs.every(function (r) {
      return r && ['any', 'v6', 'v4'].indexOf(r.family) >= 0 && ['all', 'first', 'each'].indexOf(r.scope) >= 0 && (r.classes || []).every(function (c) { return CLS.indexOf(c) >= 0; });
    });
  }
  var seeded = false;
  // сцены lay=own / v6 / v6x — один раз, когда политика заглушки уже есть (её создаёт первое чтение); -> true: изменили
  function seed(rows) {
    var p = polDb();
    if (seeded || !p) return false;
    seeded = true;
    if (scene === 'own' && !own().length) own().push({ id: 'l-0a1b2c', name: EN() ? 'Helsinki first' : 'Сначала Хельсинки', rules: [rl('any', ['vless']), rl('any', [], { method: 'even' })] });
    // v6p — «Основная» по «По протоколам» (длинные имена уровней «IPv6 · AWG 3.1»)
    if (scene === 'v6' || scene === 'v6x' || scene === 'notes' || scene === 'v6p') {
      var m = p.groups.filter(function (x) { return x.id === 'main'; })[0], lid = scene === 'v6p' ? 'v6-proto' : 'v6-first';
      if (m) { var r = arrange(m, find(lid), rows); m.tiers = r.levels.map(function (lv) { return { id: lv.id, name: lv.name, exits: lv.exits, method: lv.method, weights: {}, tolerance_ms: 30, tolerance_pct: 20 }; }); m.layout = { id: lid, custom: false, out: r.out }; if (scene === 'notes') { m.layout.fallback = true; m.layout.capped = true; } }
    }
    if (scene === 'empty') {
      var g2 = p.groups.filter(function (x) { return x.id !== 'main' && x.role !== 'ru'; })[0];
      if (g2) g2.tiers = [{ id: 't1', name: '', exits: [], method: 'best_rtt', weights: {} }];
    }
    return scene === 'own' || scene === 'v6' || scene === 'v6x' || scene === 'v6p' || scene === 'empty' || scene === 'notes';
  }
  M.fetch = function (url, init) {
    var u = new URL(url, location.href), path = u.pathname.replace(/^.*?\/api\//, '/api/'), method = ((init && init.method) || 'GET').toUpperCase();
    if (method === 'GET' && path === '/api/gw/media') {
      return json(200, { ok: true, stage: u.searchParams.get('stage') || 'exits',
        schemes: [{ id: 'tiers', stage: 'exits' }, { id: 'balancer', stage: 'exits' }], clips: [] });
    }
    var me = /^\/api\/gw\/exits\/(e-[0-9a-f]{10})\/edit$/.exec(path);
    if (me && method === 'PUT') {
      var eb0 = body(init), dry0 = u.searchParams.get('dry') === '1', eid0 = me[1];
      if (!eb0.host && !eb0.port && !eb0.raw_key) return fail(400, EN() ? 'Specify host, port or raw_key.' : 'Укажите адрес, порт или ключ.', 'field', { field: 'host' });
      var newHost = eb0.host ? (eb0.port ? eb0.host + ':' + eb0.port : eb0.host + ':443') : (eb0.port ? '203.0.113.10:' + eb0.port : 'edited.example.com:443');
      if (dry0) return json(200, { ok: true, dry: true, id: eid0, old_id: eid0, changed: true, host: newHost, group: 'main', tier: 't1', rev: db().policyRev, moves: { total: 0, by_group: {}, devices: [] }, warnings: [] });
      db().policyRev += 1;
      return json(200, { ok: true, id: eid0, old_id: eid0, changed: true, host: newHost, group: 'main', tier: 't1', rev: db().policyRev, moves: { total: 0, by_group: {}, devices: [] }, warnings: [] });
    }
    var mm = /^\/api\/gw\/exits\/(e-[0-9a-f]{10})\/move$/.exec(path);
    if (mm && method === 'POST') {
      var mb0 = body(init), dryM = u.searchParams.get('dry') === '1';
      if (!mb0.group && mb0.tier) {
        var eidM = mm[1], pdM = polDb();
        var grpM = pdM ? pdM.groups.filter(function (gg) { return gg.tiers.some(function (t) { return t.exits.indexOf(eidM) >= 0; }); })[0] : null;
        if (!grpM) return fail(404, EN() ? 'Exit not found.' : 'Выход не найден.', 'gone', { gone: true, exit: eidM });
        var targetTid = mb0.tier === 'new' ? 't' + (grpM.tiers.length + 1) : String(mb0.tier);
        if (dryM) return json(200, { ok: true, dry: true, group: grpM.id, tier: targetTid, rev: db().policyRev, moves: { total: 0, by_group: {}, devices: [] }, warnings: [] });
        grpM.tiers.forEach(function (t) { t.exits = t.exits.filter(function (x) { return x !== eidM; }); });
        var dstT = grpM.tiers.filter(function (t) { return t.id === targetTid; })[0];
        if (!dstT) { dstT = { id: targetTid, name: '', exits: [], method: 'even', weights: {}, tolerance_ms: 30, tolerance_pct: 20 }; grpM.tiers.push(dstT); }
        dstT.exits.push(eidM);
        db().policyRev += 1;
        return json(200, { ok: true, group: grpM.id, tier: dstT.id, rev: db().policyRev, moves: { total: 0, by_group: {}, devices: [] }, warnings: [] });
      }
    }
    var ms = /^\/api\/gw\/exits\/(e-[0-9a-f]{10})$/.exec(path);
    if (ms && method === 'PUT') {
      var sb0 = body(init);
      if (typeof sb0.mute_notify === 'boolean') {
        var dryS = u.searchParams.get('dry') === '1', eidS = ms[1], pdS = polDb();
        if (dryS) return json(200, { ok: true, dry: true, id: eidS, pref: { mute_notify: sb0.mute_notify }, rev: db().policyRev, moves: { total: 0, by_group: {}, devices: [] }, warnings: [] });
        if (pdS) { pdS.exit_prefs = pdS.exit_prefs || {}; pdS.exit_prefs[eidS] = Object.assign({}, pdS.exit_prefs[eidS] || {}, { mute_notify: sb0.mute_notify }); }
        db().policyRev += 1;
        return json(200, { ok: true, id: eidS, pref: { mute_notify: sb0.mute_notify }, rev: db().policyRev, moves: { total: 0, by_group: {}, devices: [] }, warnings: [] });
      }
    }
    if (method === 'GET' && path === '/api/gw/exits') {
      return base(url, init).then(function (r) { return r.json().then(function (doc) {
        if (scene === 'v6x' || scene === 'v6p') doc = withNodes(doc);
        var pdE = polDb(), epE = (pdE && pdE.exit_prefs) || {}, gsE = (pdE && pdE.groups) || [];
        if (doc && Array.isArray(doc.exits)) {
          doc.exits.forEach(function (e) {
            if (e.family === undefined) e.family = e.ip === 'v6' ? 6 : e.ip === 'v4' ? 4 : null;
            if (e.mute_notify === undefined) e.mute_notify = !!(epE[e.id] && epE[e.id].mute_notify);
            var gg = gsE.filter(function (x) { return x.id === e.group; })[0];
            var tt = gg ? gg.tiers.filter(function (x) { return x.id === e.tier; })[0] : null;
            if (e.checks === undefined) e.checks = gg ? { pace: (gg.checks && gg.checks.pace) || 'smart' } : null;
            if (e.preset === undefined) e.preset = gg ? gg.preset || 'standard' : null;
            if (e.balance === undefined) e.balance = tt ? tt.method || 'even' : null;
          });
        }
        return json(r.status, doc);
      }); });
    }
    if (method === 'GET' && path === '/api/gw/policy') {
      return read('/api/gw/exits').then(function (ex) {
        return base(url, init).then(function (r0) { return seed(ex.exits || []) ? base(url, init) : r0; });
      }).then(function (r) {
        return r.json().then(function (doc) {
          if (!doc || !doc.policy) return json(r.status, doc);
          doc.layouts_builtin = builtins(); doc.layouts_max = 12;
          doc.policy.layouts = JSON.parse(JSON.stringify(own()));
          (doc.policy.groups || []).forEach(function (x) {
            if (x.layout === undefined) x.layout = null;
            if (x.checks && x.checks.pace === undefined) x.checks.pace = 'smart';
          });
          return json(r.status, doc);
        });
      });
    }
    var m = /^\/api\/gw\/groups\/([a-z0-9-]+)\/layout$/.exec(path);
    if (m && method === 'POST') {
      var b = body(init), dry = !!b.dry || u.searchParams.get('dry') === '1', gid = m[1];
      var p = polDb(), grp = p ? p.groups.filter(function (x) { return x.id === gid; })[0] : null;
      if (!grp) return fail(404, EN() ? 'Already deleted elsewhere — reload the page.' : 'Уже удалено в другом месте — обновите страницу.', 'gone', { gone: true, group: gid });
      if (grp.role === 'ru') return fail(409, EN() ? 'A domestic group has no layout templates: each key is a level of its own.' : 'У внутренней группы шаблонов расстановки нет: каждый ключ — своим уровнем.', 'layout_ru');
      var tpl = find(b.layout);
      if (!tpl) return fail(400, (EN() ? 'No such layout template: ' : 'Нет такого шаблона расстановки: ') + String(b.layout) + '.', 'field', { field: 'layout' });
      if (dry && scene === 'err') return fail(500, EN() ? 'The server didn’t respond in time. Try again later.' : 'Сервер не ответил вовремя. Попробуйте позже.', 1);
      if (dry && scene === 'hold') return new Promise(function () {});
      return read('/api/gw/exits').then(function (ex) {
        var rows = ex.exits || [], res = arrange(grp, tpl, rows), dv = {};
        rows.forEach(function (r) { dv[r.id] = r.devices || 0; });
        var moved = 0; res.levels.slice(1).forEach(function (lv) { lv.exits.forEach(function (id) { moved += dv[id] || 0; }); });
        res.out.forEach(function (id) { moved += dv[id] || 0; });
        var pc = gid === 'main' && !!grp.per_connection;
        if (dry) return json(200, Object.assign({ ok: true, dry: true, rev: db().policyRev, group: gid, layout: { id: tpl.id, custom: /^l-/.test(tpl.id) }, warnings: [], moves: { total: 0, by_group: {}, devices: [] }, devices: { moved: pc ? 0 : moved, devices: [], per_conn: pc } }, res));
        grp.tiers = res.levels.map(function (lv) { return { id: lv.id, name: lv.name, exits: lv.exits, method: lv.method, weights: {}, tolerance_ms: 30, tolerance_pct: 20 }; });
        grp.layout = { id: tpl.id, custom: /^l-/.test(tpl.id), out: res.out };
        if (res.fallback) grp.layout.fallback = true;
        if (res.merged) grp.layout.capped = true;
        db().policyRev += 1;
        return json(200, Object.assign({ ok: true, rev: db().policyRev, group: gid, warnings: [], moves: { total: 0, by_group: {}, devices: [] } }, res));
      });
    }
    if (path === '/api/gw/layouts' && method === 'POST') {
      var nb = body(init);
      if (own().length >= 12) return fail(409, EN() ? 'At most 12 own layout templates: delete one you do not need.' : 'Своих шаблонов расстановки — не больше 12: удалите ненужный.', 'layouts_many');
      if (!nameOk(nb.name) || !rulesOk(nb.rules)) return fail(400, EN() ? 'layouts[0]: a level rule that is not understood' : 'layouts[0]: непонятное правило уровня', 'field', { field: 'layouts[0]' });
      var nid = 'l-' + ('00000' + Math.floor(Math.random() * 0xffffff).toString(16)).slice(-6);
      own().push({ id: nid, name: nb.name.trim(), rules: nb.rules });
      db().policyRev += 1;
      return json(200, { ok: true, id: nid, layouts: own() });
    }
    var ml = /^\/api\/gw\/layouts\/(l-[0-9a-f]{6})$/.exec(path);
    if (ml && (method === 'PUT' || method === 'DELETE')) {
      var x = own().filter(function (y) { return y.id === ml[1]; })[0];
      if (!x) return fail(404, EN() ? 'Already deleted elsewhere — reload the page.' : 'Уже удалено в другом месте — обновите страницу.', 'gone', { gone: true, layout: ml[1] });
      if (method === 'PUT') {
        var eb = body(init);
        if (!nameOk(eb.name) || !rulesOk(eb.rules)) return fail(400, EN() ? 'layouts[0]: a level rule that is not understood' : 'layouts[0]: непонятное правило уровня', 'field', { field: 'layouts[0]' });
        x.name = eb.name.trim(); x.rules = eb.rules;
        db().policyRev += 1;
        return json(200, { ok: true, id: x.id, layouts: own() });
      }
      var pd = polDb(), hit = [];
      pd.layouts = own().filter(function (y) { return y.id !== x.id; });
      pd.groups.forEach(function (gg) { if (gg.layout && gg.layout.id === x.id) { gg.layout = (gg.layout.out || []).length ? { id: null, custom: false, out: gg.layout.out } : null; hit.push(gg.id); } });
      db().policyRev += 1;
      return json(200, { ok: true, id: x.id, groups: hit, layouts: pd.layouts });
    }
    return base(url, init);
  };
})(window);
