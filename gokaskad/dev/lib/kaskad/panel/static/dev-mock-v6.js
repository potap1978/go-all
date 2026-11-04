/* Kaskad v3.3.7.17 V6T V6 — демо «IPv6 для устройств» для ?mock=1 (поверх dev-mock.js): GET /api/gw/v6 (форма
   v6net.view) и PUT /api/gw/v6 {on?, prefix?, off?, ver, yes?} с прогоном ?dry=1 ({dry, ver, changes, confirm}). Только
   для проверки вида без сервера (снимки, детектор). Данные — как на доске r2: сеть fd00:db8:77::/48, «напрямую» —
   2001:db8::5, выходы «Хельсинки» (IPv6 есть) и «Вена» (нет); протоколы — установленные и включённые в моке.
   Сцены — параметром адреса v6=:
     on        IPv6 включён                 restored  включён в копии другого сервера (why restored)
     kernel    IPv6 выключен в ядре (avail)  sys       disable_ipv6 (avail)
     mtu       у WireGuard MTU 1216          kindoff   включён, у WireGuard IPv6 выключен (off)
     nodirect  у сервера нет IPv6 наружу     many      9 выходов
     kernelon  включён в записи, но IPv6 выключен в ядре (want, avail) — выключить можно, включить нельзя
     stepfail  запись идёт 3 с и падает 409 v6_step (окно заперто; закрыли — отказ тостом)
     lost      запись проходит, а ответ обрывается (сеть): окно перечитывает состояние
   Запись без on — как сервер (v6net._record): restored не включает. Перезапуск OpenVPN — когда меняется его server-ipv6:
   первое включение или смена сети после него (sticky), как v6net.changes.
   Отказы: «Своя…» не /48 внутри fd00::/8 — 400 prefix_bad; fd00:db8:78::/48 — 409 prefix_taken; запись без ver — 400,
   с чужой — 409 object_changed; перезапуск OpenVPN без yes — 409 need: "confirm". */
(function (g) {
  'use strict';
  var M = g.KASKAD_MOCK;
  if (!M || !M.fetch) { return; }
  var Q = new URLSearchParams(location.search);
  var scene = Q.get('v6') || '';
  var base = M.fetch;
  var EN = function () { return typeof document !== 'undefined' && document.documentElement.lang === 'en'; };
  var ML = function (ru, en) { return EN() ? en : ru; };
  var P0 = 'fd00:db8:77::/48';
  var on0 = scene === 'on' || scene === 'kindoff' || scene === 'mtu' || scene === 'nodirect' || scene === 'many' || scene === 'kernelon';
  var S = { on: on0, want: on0 || scene === 'restored', prefix: P0, off: scene === 'kindoff' ? ['wg'] : [], sticky: on0 ? ['openvpn'] : [], ver: 1 };
  var POOL = { wg: [1], awg1: [2], awg2: [3], awg3: [4], openvpn: [9, 10], ocserv: [6], ikev2: [8], l2tp: [5], pptp: [5], sstp: [5] };
  var NET = ['wg', 'awg1', 'awg2', 'awg3', 'openvpn', 'ocserv', 'ikev2'], PPP = ['l2tp', 'pptp', 'sstp'];
  function json(status, doc) { return Promise.resolve(new Response(JSON.stringify(doc), { status: status, headers: { 'Content-Type': 'application/json' } })); }
  function fail(status, text, code, data) { return json(status, { ok: false, error: text, code: code, data: data || { reason: code } }); }
  // v6k=board — протоколы доски r2 (WireGuard, AmneziaWG 3.1, OpenVPN, OpenConnect, IKEv2, L2TP/PPTP/SSTP) вместо установленных
  var BOARD = Q.get('v6k') === 'board' ? ['wg', 'awg3', 'openvpn', 'ocserv', 'ikev2', 'l2tp', 'pptp', 'sstp'] : null;
  function enabled() {
    if (BOARD) return BOARD.slice();
    var db = M.db ? M.db() : null, ib = db && db.inbounds ? db.inbounds : {};
    return NET.concat(PPP).filter(function (k) { return ib[k] && ib[k].installed && ib[k].enabled !== false; });
  }
  function net6(pfx, n) { var h = pfx.split('::')[0]; return n === 8 ? h + ':800::1:0/112' : h + ':' + (n * 256).toString(16) + '::/64'; }
  function avail() { return scene === 'kernel' || scene === 'kernelon' ? { ok: false, why: 'kernel_off' } : scene === 'sys' ? { ok: false, why: 'sys_off' } : { ok: true }; }
  function working(s) { return s.on && avail().ok; }
  function kinds(s) {
    var out = {};
    enabled().forEach(function (k) {
      var why = PPP.indexOf(k) >= 0 ? 'ppp' : scene === 'mtu' && k === 'wg' ? 'mtu' : s.off.indexOf(k) >= 0 ? 'kind_off' : !working(s) ? (scene === 'restored' ? 'restored' : avail().ok ? 'off' : avail().why) : null;
      var r = { on: !why, net6: PPP.indexOf(k) >= 0 ? [] : POOL[k].map(function (n) { return net6(s.prefix, n); }), net4: POOL[k].map(function (n) { return '10.77.' + n + '.0/24'; }) };
      if (why) r.why = why;
      if (why === 'mtu') r.mtu = 1216;
      out[k] = r;
    });
    return out;
  }
  function exits() {
    var L = [{ id: 'hel', name: ML('Хельсинки', 'Helsinki'), v6: true, addr6: '2001:db8:20::7', loc: 'FI' }, { id: 'vie', name: ML('Вена', 'Vienna'), v6: false, loc: 'AT' }];
    if (scene === 'many') ['Рига', 'Варшава', 'Прага', 'Осло', 'Милан', 'Мадрид', 'Дублин'].forEach(function (n, i) { L.push({ id: 'x' + i, name: n, v6: i % 3 === 0 ? true : i % 3 === 1 ? false : null }); });
    return L;
  }
  function view() {
    var doc = { ok: true, on: working(S), want: S.want, prefix: S.prefix, off: S.off.slice(), sticky: S.sticky.slice(), avail: avail(),
      direct: scene === 'nodirect' ? { ok: false, why: 'node_no_v6' } : { ok: true, addr6: '2001:db8::5' }, kinds: kinds(S), exits: exits(),
      closed: {}, devices: working(S) ? { open: 5, closed: 2 } : { open: 0, closed: 0 }, cap: { oc: true, ikev2: true }, ovpn6: [], ver: 'v6-' + S.ver };
    if (scene === 'restored' && !S.touched) doc.why = 'restored';
    else if (S.on && !avail().ok) doc.why = avail().why;
    return doc;
  }
  function changes(a, b) {
    var ka = enabled().filter(function (k) { return NET.indexOf(k) >= 0 && a.on && a.off.indexOf(k) < 0; });
    var kb = enabled().filter(function (k) { return NET.indexOf(k) >= 0 && b.on && b.off.indexOf(k) < 0; });
    var moved = enabled().filter(function (k) { return NET.indexOf(k) >= 0 && ((ka.indexOf(k) >= 0) !== (kb.indexOf(k) >= 0) || (kb.indexOf(k) >= 0 && a.prefix !== b.prefix)); });
    var srv = function (s, k) { return enabled().indexOf('openvpn') >= 0 && (k.indexOf('openvpn') >= 0 || s.sticky.indexOf('openvpn') >= 0) ? s.prefix : null; };
    var restart = srv(a, ka) !== srv(b, kb) ? ['openvpn'] : [];
    var soft = {};
    if (kb.indexOf('wg') >= 0 && moved.indexOf('wg') >= 0) soft.wg = 2;
    if (kb.indexOf('openvpn') >= 0 && moved.indexOf('openvpn') >= 0) soft.openvpn = 1;
    return { on: [a.on, b.on], prefix: [a.prefix, b.prefix], restart: restart, reload: moved.filter(function (k) { return k === 'ocserv'; }),
      live: moved.filter(function (k) { return k !== 'ocserv' && k !== 'openvpn'; }).concat(restart.length ? [] : moved.filter(function (k) { return k === 'openvpn'; })),
      soft: soft, dns: b.on && !a.on ? 'start' : a.on && !b.on ? 'stop' : null, xray: a.on !== b.on ? 'hot' : null, probe: b.on && !a.on,
      devices: b.on ? { open: 5, closed: 2 } : { open: 0, closed: 0 }, closed: {} };
  }
  M.fetch = function (url, init) {
    var u = new URL(String(url), location.href), path = u.pathname.replace(/^.*?\/api\//, '/api/'), method = ((init && init.method) || 'GET').toUpperCase();
    if (path !== '/api/gw/v6') return base(url, init);
    if (method === 'GET') return json(200, view());
    if (method !== 'PUT') return base(url, init);
    var body = {};
    try { body = init && init.body ? JSON.parse(init.body) : {}; } catch (e) { body = {}; }
    var dry = u.searchParams.get('dry') === '1' || body.dry === true;
    var bad = Object.keys(body).filter(function (f) { return ['on', 'prefix', 'off', 'ver', 'yes', 'dry'].indexOf(f) < 0; });
    if (bad.length) return fail(400, ML('Поле «' + bad[0] + '» здесь не принимается.', 'The field “' + bad[0] + '” is not accepted here.'), 'field');
    if (!dry && !body.ver) return fail(400, 'ver', 'ver_required');
    if (!dry && body.ver !== 'v6-' + S.ver) return fail(409, ML('Настройки уже изменили — обновите окно.', 'The settings were changed — refresh the window.'), 'object_changed');
    var next = { on: body.on === undefined ? S.want && !(scene === 'restored' && !S.touched) : !!body.on, prefix: S.prefix, off: body.off === undefined ? S.off.slice() : body.off.slice(), sticky: S.sticky.slice() };
    if (typeof body.prefix === 'string' && body.prefix !== 'keep') {
      var p = body.prefix.trim().toLowerCase();
      if (!/^fd[0-9a-f]{2}:[0-9a-f]{1,4}(:[0-9a-f]{1,4})?::\/48$/.test(p)) return fail(400, ML('сеть IPv6 — ровно /48 внутри fd00::/8', 'the IPv6 network must be a /48 inside fd00::/8'), 'prefix_bad');
      if (p === 'fd00:db8:78::/48') return fail(409, ML('сеть ' + p + ' уже есть на сервере: Docker', 'network ' + p + ' is already on the server: Docker'), 'prefix_taken');
      next.prefix = p;
    }
    if (next.on && !avail().ok) return fail(409, ML('IPv6 выключен в ядре сервера', 'IPv6 is disabled in the server’s kernel'), avail().why);
    var cur = { on: working(S), prefix: S.prefix, off: S.off, sticky: S.sticky };
    var ch = changes(cur, next);
    var items = ch.restart.map(function () { return ML('перезапустится OpenVPN — его устройства переподключатся', 'OpenVPN restarts — its devices reconnect'); });
    if (dry) return new Promise(function (ok) { setTimeout(function () { ok(json(200, { ok: true, dry: true, ver: 'v6-' + S.ver, changes: ch, confirm: items })); }, 300); });
    if (items.length && !body.yes) return fail(409, items.join('; ') + ML('. Повторите с подтверждением.', '. Repeat with the confirmation.'), 'confirm', { reason: 'confirm', need: 'confirm', consequences: items });
    if (scene === 'stepfail') return new Promise(function (ok) { setTimeout(function () {
      ok(fail(409, ML('Шаг «nft» не прошёл: nft: syntax error. IPv6 выключен, всё вернули как было.', 'The step “nft” failed: nft: syntax error. IPv6 is off, everything is as before.'), 'v6_step', { reason: 'v6_step', step: 'nft', undo: [] }));
    }, 3000); });
    S.on = next.on; S.want = next.on; S.prefix = next.prefix; S.off = next.off; S.touched = true;
    if (next.on && enabled().indexOf('openvpn') >= 0 && S.sticky.indexOf('openvpn') < 0) S.sticky.push('openvpn');
    S.ver += 1;
    if (scene === 'lost') return new Promise(function (ok, no) { setTimeout(function () { no(new TypeError('Failed to fetch')); }, 800); });
    return new Promise(function (ok) { setTimeout(function () {
      ok(json(200, { ok: true, on: working(S), prefix: S.prefix, changed: true, changes: ch, warnings: [], ver: 'v6-' + S.ver,
        text: working(S) ? ML('IPv6 устройств включён · ', 'IPv6 of the devices is on · ') + S.prefix : ML('IPv6 устройств выключен', 'IPv6 of the devices is off') }));
    }, 500); });
  };
})(window);
