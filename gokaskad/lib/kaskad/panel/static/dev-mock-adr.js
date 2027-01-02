/* Kaskad v3.3.7.15 (F10–F13, F12а) — демо «Настройки › Сервер › Адреса сервера» для ?mock=1 (поверх dev-mock.js):
   GET /api/gw/addresses (compose: addresses, addresses6, checked_at; mip; page — строки с кодами, как
   gw/addresses.page; ver) и записи PUT …/in, …/in6, …/give, …/direct, …/out, …/exit, POST …/reset с ver из чтения
   и POST …/spread (F12б «Разнести выходы»; прогон dry — без ver) (нет ver — 400 ver_required, другой — 409 object_changed), замками (409 отказ словами) и подтверждениями (409
   need: "confirm" с consequences; тот же запрос с yes: true пишет). Только для проверки вида без сервера.
   Адреса по умолчанию (кадр Д1): IPv4 — адрес сервера (host=, по умолчанию 203.0.113.5; кадры макета —
   host=203.0.113.10), 203.0.113.11, 198.51.100.7 (NAT 10.0.0.5), 198.51.100.8 (добавлен вручную, на сервере его нет);
   IPv6 — 2001:db8:10::5 (статический, в AAAA-записи, выдаётся строкой) и 2001:db8:10::6 (SLAAC). Домен в строках
   «Домен» — домен сайта (site=ok и др. в dev-mock.js); A-записи домена мока — на адрес сервера и 203.0.113.11.
   Сцены — параметром адреса adr=:
     c1  один IPv4, IPv6 нет            c2  IPv6 нет      c3  IPv6 выключен в ядре (ipv6_off: true)
     c4  IPv6 без маршрута наружу        c5  адрес пропал (как по умолчанию: 198.51.100.8)
     c6  префикс IPv6 сменился (событие ленты ip6_prefix_changed; старый адрес устаревает, 3 ч)
     c7  IPv6 снаружи виден другим адресом   c8  загрузка (ответа нет)   c9  ошибка чтения (500)
     c10 шлюз выключен (GET /api/gw — enabled: false)
   Обрыв связи (П2 REV-3315-fin: запись при VLESS Reality перезапускает xray — панель за 443 теряет ответ):
     drop     запись прошла, её ответ оборвался, чтения ~1,5 с после неё — тоже (перечитывание через 2 с отвечает)
     dropget  запись прошла и ответила, следующее чтение оборвалось (одно)
     down     запись прошла, ответ оборвался, чтения не отвечают 15 с (перечитывание не выходит — обычная ошибка)
     empty    запись прошла, ответ — пустое тело (200)
     after    запись ответила с xray_after: true (ядро П3: перезапуск xray — после ответа): чтения 1,5 с обрываются,
              дальше чтения несут warnings «xray не перезапустился…» (как ядро: пока xray не догонит; здесь — до конца)
   Без adr= — обычный ход (Д1); 203.0.113.11 — второй адрес eth0 (secondary). ex6=1 — ещё выход «Стокгольм · VLESS» по
   IPv6 (адрес узла 2001:db8:50::7): узел «маршрут IPv6», пунктир и строка «подключается по IPv6» в «Выходе».
   v3.3.7.17 «Несколько IP» (Ш7а, CONTRACT-3317-give §6, §8, §9): page.v4/v6[].n и codes[0] у IPv4 — accept_give | reserve |
   off; GET give (режим, «Строки IPv6», элементы с users/pinned/files, seen) и nums; PUT …/role {ip, role, yes?} и PUT
   …/give {mode? | v6?} с ?dry=1 ({dry, ver, changes, confirm}), отказы host_role / no_route / address_not_here, 409
   need: "confirm" со списком устройств. Кто какой адрес берёт — HRW по пользователю, как exits.hrw (добавили адрес —
   переезжает ≈ 1/N). Сцены доски kaskad-mip r1 (адреса 192.0.2.x, 23 пользователя):
     give     А1/А2: 192.0.2.10 (адрес для клиентов, 1) · .20 (2) · .30 (3) выдаются, .40 (5) резерв без пути наружу, .50 нет
              на сервере; 2001:db8:10::5 (4) выдаётся, ::6 резерв; «Забрали новое» 7 из 9
     give1    А2·один: выдаётся только адрес для клиентов
     givedom  А2·домен: адрес для клиентов — example.com, A → 192.0.2.10
     givedns  А2·DNS: адрес для клиентов — example.com, A-записи неизвестны (warn dns_unknown)
     givenull блок выдачи не собран: give: null и строка warnings (REV-3317-Sh5 З-3) */
(function (g) {
  'use strict';
  var M = g.KASKAD_MOCK;
  if (!M || !M.fetch) { return; }
  var Q = new URLSearchParams(location.search);
  var scene = Q.get('adr') || '', EX6 = Q.get('ex6') === '1';
  var SRV = /^\d{1,3}(\.\d{1,3}){3}$/.test(Q.get('host') || '') ? Q.get('host') : '203.0.113.5';
  var IP2 = SRV === '203.0.113.11' ? '203.0.113.12' : '203.0.113.11', DOM = 'example.com';
  var R5 = '2001:db8:10::5', R6 = '2001:db8:10::6', N5 = '2001:db8:20::5';
  var base = M.fetch;
  var EN = function () { return typeof document !== 'undefined' && document.documentElement.lang === 'en'; };
  var L = function (ru, en) { return EN() ? en : ru; };
  var now = function () { return Math.floor(Date.now() / 1000); };
  var iso = function (s) { return new Date(s * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z'); };

  // ── состояние мока ─────────────────────────────────────────────────────────────────────────────────────────────────
  var st = {
    v4: [{ ip: SRV, iface: 'eth0', origin: 'iface', found: true, primary: true, client: true, route_ok: true, route: 'default', in_dns: true },
      { ip: IP2, iface: 'eth0', origin: 'iface', found: true, primary: false, client: false, route_ok: true, route: 'default', in_dns: true },
      { ip: '198.51.100.7', iface: 'eth1', origin: 'nat', local: '10.0.0.5', found: true, primary: false, client: false, route_ok: true, route: 'eth1', in_dns: false },
      { ip: '198.51.100.8', iface: '', origin: 'manual', found: false, primary: false, client: false, route_ok: false, route: null, in_dns: false }],
    v6: [{ ip: R5, iface: 'eth0', prefix: 64, deprecated: false, dynamic: false, valid_lft: null, route_ok6: true, echo6: R5, in_dns: true },
      { ip: R6, iface: 'eth0', prefix: 64, deprecated: false, dynamic: true, valid_lft: 86400, route_ok6: true, echo6: R6, in_dns: false }],
    in4: [SRV, IP2, '198.51.100.7'], in6: null, give6: R5, out: [SRV, IP2], direct: null, src: {}, at: now() - 120,
    panel4: [SRV], panel6: [], aaaa: [R5]
  };
  if (scene === 'c1') { st.v4 = st.v4.slice(0, 1); st.v6 = []; st.in4 = null; st.out = null; st.give6 = null; st.aaaa = []; }
  if (scene === 'c2' || scene === 'c3') { st.v6 = []; st.give6 = null; st.aaaa = []; }
  if (scene === 'c4') { st.v6.forEach(function (a) { a.route_ok6 = false; }); st.give6 = null; }
  if (scene === 'c6') {
    st.v6 = [{ ip: R5, iface: 'eth0', prefix: 64, deprecated: true, dynamic: false, valid_lft: 3 * 3600, route_ok6: true, echo6: R5, in_dns: true },
      { ip: N5, iface: 'eth0', prefix: 64, deprecated: false, dynamic: false, valid_lft: null, route_ok6: true, echo6: N5, in_dns: false }];
    if (M.emit) {
      M.emit('alert', { id: Date.now(), ts: now() - 600, kind: 'ip6_prefix_changed', key: 'gw_live.event.ip6_prefix_changed',
        args: { iface: 'eth0', old: '2001:db8:10::/64', new: '2001:db8:20::/64', suggest: N5 },
        text: L('Префикс IPv6 на eth0 сменился: 2001:db8:10::/64 → 2001:db8:20::/64. Новый адрес — ' + N5 + '; роль сама не переносится.',
          'The IPv6 prefix on eth0 changed: 2001:db8:10::/64 → 2001:db8:20::/64. The new address is ' + N5 + '; the role doesn’t move by itself.') });
    }
  }
  if (scene === 'c7') { st.v6[0].echo6 = '2001:db8:77::1'; st.give6 = null; }

  // ── v3.3.7.17: выдача по адресам (give, nums, пользователи, файлы, «Забрали новое», Ш9 drop_dark/back, Ш10 rotate) ──────
  var MIP = /^(give|dark)/.test(scene), DOMH = scene === 'givedom' || scene === 'givedns' ? DOM : '', AREC = scene === 'givedom' ? ['192.0.2.10'] : [];
  if (MIP) {
    SRV = '192.0.2.10'; IP2 = '192.0.2.20';
    st.v4 = [{ ip: SRV, iface: 'eth0', origin: 'iface', found: true, primary: true, client: !DOMH, route_ok: true, route: 'default', in_dns: true },
      { ip: IP2, iface: 'eth0', origin: 'iface', found: true, primary: false, client: false, route_ok: true, route: 'default', in_dns: false },
      { ip: '192.0.2.30', iface: 'eth0', origin: 'iface', found: true, primary: false, client: false, route_ok: true, route: 'default', in_dns: false },
      { ip: '192.0.2.40', iface: 'eth1', origin: 'iface', found: true, primary: false, client: false, route_ok: false, route: 'eth1', in_dns: false },
      { ip: '192.0.2.50', iface: '', origin: 'manual', found: false, primary: false, client: false, route_ok: false, route: null, in_dns: false }];
    st.in4 = [SRV, IP2, '192.0.2.30', '192.0.2.40']; st.out = [SRV, IP2]; st.panel4 = [SRV];
  }
  var NAMES = ['Мама|Mom', 'Папа|Dad', 'Ольга|Olga', 'Пётр|Peter', 'Анна|Anna', 'Борис|Boris', 'Вера|Vera', 'Глеб|Gleb', 'Дина|Dina', 'Егор|Egor', 'Зоя|Zoya',
    'Илья|Ilya', 'Кира|Kira', 'Лев|Lev', 'Мила|Mila', 'Нина|Nina', 'Олег|Oleg', 'Рита|Rita', 'Семён|Semyon', 'Тая|Taya', 'Фёдор|Fyodor', 'Юля|Yulia', 'Яна|Yana'];
  var UN = MIP ? 23 : 4;
  var uname = function (i) { var p = NAMES[i % NAMES.length].split('|'); return L(p[0], p[1]); };
  var USERS = []; for (var ui = 0; ui < UN; ui++) USERS.push('u-mip' + ui);
  st.give4 = MIP && scene !== 'give1' ? [SRV, IP2, '192.0.2.30'] : [];
  if (scene === 'givedom') st.give4 = [IP2, '192.0.2.30'];
  if (scene === 'give1') st.give6 = null;
  st.mode = null; st.v6s = null;                     // «Строки IPv6» сервера (st.v6 — адреса IPv6)
  st.dropDark = true;
  st.rotate = scene === 'dark' ? { every_d: 14, since: now() - 3 * 86400, base: 1 } : null;
  st.dark = scene === 'dark' ? { '192.0.2.20': { since: now() - 1800 } } : {};
  st.nums = MIP ? { next: 6, items: [{ ip: SRV, n: 1 }, { ip: IP2, n: 2 }, { ip: '192.0.2.30', n: 3 }, { ip: R5, n: 4 }, { ip: '192.0.2.40', n: 5 }] }
    : st.give6 ? { next: 2, items: [{ ip: st.give6, n: 1 }] } : { next: 1, items: [] };
  st.pins = MIP ? { '192.0.2.10': 1, '192.0.2.20': 3, '192.0.2.40': 1 } : {};
  // устройства с файлами: [устройство, пользователь (номер), виды, адрес файла]
  st.files = [];
  if (MIP) {
    st.files.push({ device: { id: 'd-mom', name: L('Телефон Мамы', 'Mom’s phone') }, user: 0, kinds: ['wg', 'awg3'], ip: IP2 },
      { device: { id: 'd-dacha', name: L('Роутер на даче', 'Dacha router') }, user: 0, kinds: ['awg2'], ip: IP2 },
      { device: { id: 'd-olga', name: L('iPad Ольги', 'Olga’s iPad') }, user: 2, kinds: ['wg'], ip: IP2 });
    for (var fi = 0; fi < 12; fi++) st.files.push({ device: { id: 'd-f' + fi, name: L('Ноутбук ', 'Laptop ') + uname(fi + 4) }, user: fi + 4, kinds: ['openvpn'], ip: SRV });
  }
  st.seen = MIP ? { since: iso(now() - 86400), fresh: 7, total: 9, stale: [{ id: USERS[2], name: uname(2), days: 3 }, { id: USERS[3], name: uname(3), days: 9 }] } : null;

  // ── как gw/addresses.page и mip.status ─────────────────────────────────────────────────────────────────────────────
  function found4(ip) { return st.v4.some(function (a) { return a.ip === ip && a.found; }); }
  function a4(ip) { return st.v4.filter(function (a) { return a.ip === ip; })[0] || null; }
  function a6(ip) { return st.v6.filter(function (a) { return a.ip === ip; })[0] || null; }
  function directWhy() {
    var d = st.direct; if (!d) return null;
    var a = a4(d);
    if (!a || !a.found) return 'gone';
    if (st.out && st.out.indexOf(d) < 0) return 'not_out';
    if (a.route_ok !== true) return 'route';
    return null;
  }
  function give6State() {
    var ip = st.give6; if (!ip) return { ip: null, on: false, why: null };
    if (st.in6 && st.in6.indexOf(ip) < 0) return { ip: ip, on: false, why: 'off' };
    var a = a6(ip), why = null;
    if (!a) why = 'gone'; else if (a.deprecated) why = 'deprecated'; else if (!a.route_ok6) why = 'no_route6'; else if (a.echo6 && a.echo6 !== ip) why = 'echo_other';
    return { ip: ip, on: why === null, why: why };
  }
  function page() {
    var acts = !!st.direct && directWhy() === null, v4 = [], v6 = [], here6 = {};
    st.v4.forEach(function (a) {
      var c = [!acc4(a.ip) ? 'off' : st.give4.indexOf(a.ip) >= 0 || isHost(a.ip) ? 'accept_give' : 'reserve'];
      if (a.origin === 'host' || a.found === false) c.push('gone');
      if (st.panel4.indexOf(a.ip) >= 0) c.push('lock_panel');
      if (a.client) c.push('lock_host');
      if (a.primary && !acts) c.push('route_src');
      if (a.ip === st.direct) c.push('direct');
      v4.push({ ip: a.ip, iface: a.iface || '', codes: c, out: acc4(a.ip) && a.found !== false && (st.out === null || st.out.indexOf(a.ip) >= 0), n: numOf(a.ip) });
    });
    st.v6.forEach(function (a) {
      here6[a.ip] = 1;
      var c = [st.in6 !== null && st.in6.indexOf(a.ip) < 0 ? 'off' : a.ip === st.give6 ? 'accept_give' : 'reserve'], row = { ip: a.ip, iface: a.iface || '', codes: c, n: numOf(a.ip) };
      if (a.deprecated) c.push('deprecated');
      if (a.dynamic && a.valid_lft !== null) c.push('dynamic');
      if ((a.deprecated || a.dynamic) && typeof a.valid_lft === 'number') row.hours = Math.max(0, Math.ceil((a.valid_lft - Math.max(0, now() - st.at)) / 3600));
      if (!a.route_ok6) c.push('no_route6');
      if (a.echo6 && a.echo6 !== a.ip) { c.push('echo_other'); row.seen_as = a.echo6; }
      if (st.panel6.indexOf(a.ip) >= 0) c.push('lock_panel');
      if (st.aaaa.indexOf(a.ip) >= 0) c.push('lock_aaaa');
      v6.push(row);
    });
    (st.in6 || []).forEach(function (ip) { if (!here6[ip]) { here6[ip] = 1; v6.push({ ip: ip, iface: '', codes: [ip === st.give6 ? 'accept_give' : 'reserve', 'gone'], n: numOf(ip) }); } });
    if (st.give6 && !here6[st.give6] && st.in6 === null) v6.push({ ip: st.give6, iface: '', codes: ['accept_give', 'gone'], n: numOf(st.give6) });
    return { v4: v4, v6: v6, codes: ['accept', 'accept_give', 'reserve', 'off', 'deprecated', 'dynamic', 'no_route6', 'echo_other', 'gone', 'lock_panel', 'lock_host', 'lock_aaaa', 'route_src', 'direct'] };
  }
  function ver() {
    var s = JSON.stringify([st.in4, st.in6, st.give6, st.out, st.direct, st.src, st.give4, st.mode, st.v6s, st.nums, st.dropDark, st.rotate, st.dark]), h = 5381;
    for (var i = 0; i < s.length; i++) h = (h * 33 + s.charCodeAt(i)) >>> 0;
    return ('00000000' + h.toString(16)).slice(-8);
  }
  // ── выдача v3.3.7.17: как give.block / give.changes (CONTRACT-3317-give §8, §9) ──────────────────────────────────────
  function acc4(ip) { return st.in4 === null || st.in4.indexOf(ip) >= 0; }
  function isHost(ip) { return DOMH ? AREC.indexOf(ip) >= 0 : ip === SRV; }
  function numOf(ip) { var x = st.nums.items.filter(function (y) { return y.ip === ip; })[0]; return x ? x.n : null; }
  function ipOfN(n) { var x = st.nums.items.filter(function (y) { return y.n === n; })[0]; return x ? x.ip : null; }
  function giveNum(ip) { if (numOf(ip) === null) { st.nums.items.push({ ip: ip, n: st.nums.next }); st.nums.next += 1; } }
  function why4(ip) { var a = a4(ip); return !acc4(ip) ? 'off' : !a || !a.found ? 'gone' : a.route_ok !== true ? 'no_route' : null; }
  // FNV-1a и перемешивание murmur3 (у djb2 исход решал последний знак адреса — все пользователи на одном адресе)
  function hash(x) { var h = 2166136261; for (var i = 0; i < x.length; i++) { h ^= x.charCodeAt(i); h = Math.imul(h, 16777619); }
    h ^= h >>> 16; h = Math.imul(h, 0x85ebca6b); h ^= h >>> 13; h = Math.imul(h, 0xc2b2ae35); h ^= h >>> 16; return h >>> 0; }
  function hrw(uid, ids) { var best = null, bh = -1; ids.forEach(function (id) { var h = hash(uid + '|' + id); if (h > bh) { bh = h; best = id; } }); return best; }
  // элементы выдачи на state s: адрес для клиентов (id h) + записанные IPv4, которые действуют, по номерам
  function pool4(s) {
    var host = DOMH ? 'h' : SRV, out = [host];
    var dOn = s.dropDark !== undefined ? s.dropDark !== false : st.dropDark !== false;
    var dMap = s.dark || st.dark || {};
    s.give4.forEach(function (ip) {
      if (ip !== host && !isHost(ip) && why4(ip) === null && !(dOn && dMap[ip]) && out.indexOf(ip) < 0) out.push(ip);
    });
    return out;
  }
  // адрес файла, QR и «как выдача» пользователя i: one / all — адрес для клиентов, mix — HRW по пользователю
  function endpoint(s, i) { var p = pool4(s); return (s.mode || 'mix') !== 'mix' || p.length < 2 ? p[0] : hrw(USERS[i], p); }
  function el4(id) { return id === 'h' ? { n: null, fam: 4 } : { n: numOf(id), fam: 4 }; }
  function snap() { return { give4: st.give4.slice(), mode: st.mode, in4: st.in4 ? st.in4.slice() : null, dropDark: st.dropDark, dark: Object.assign({}, st.dark) }; }
  function changesOf(before, after) {
    var addr = [], re = [];
    var hold = { give4: st.give4, mode: st.mode, in4: st.in4, dropDark: st.dropDark, dark: st.dark };
    var at = function (s, i) { st.give4 = s.give4; st.mode = s.mode; st.in4 = s.in4; st.dropDark = s.dropDark; st.dark = s.dark; return endpoint(s, i); };
    for (var i = 0; i < USERS.length; i++) {
      var b = at(before, i), a = at(after, i);
      if (a !== b) addr.push({ device: { id: 'd-u' + i, name: L('Телефон · ', 'Phone · ') + uname(i) }, user: { id: USERS[i], name: uname(i) }, before: el4(b), after: el4(a) });
    }
    st.files.forEach(function (f) {
      var a = at(after, f.user), b = at(before, f.user), fileAt = DOMH && isHost(f.ip) ? 'h' : f.ip;
      st.give4 = after.give4; st.mode = after.mode; st.in4 = after.in4; st.dropDark = after.dropDark; st.dark = after.dark;
      var hard = !acc4(f.ip);
      if (a !== fileAt && (b === fileAt || hard)) re.push({ device: f.device, user: { id: USERS[f.user], name: uname(f.user) }, kinds: f.kinds, hard: hard });
    });
    st.give4 = hold.give4; st.mode = hold.mode; st.in4 = hold.in4; st.dropDark = hold.dropDark; st.dark = hold.dark;
    return { addr: addr, reissue: re };
  }
  function rotateDoc(poolLen) {
    if (!st.rotate) return null;
    var per = st.rotate.every_d * 86400, cur = now();
    var k = Math.max(0, Math.floor((cur - st.rotate.since) / per));
    return { every_d: st.rotate.every_d, epoch: (st.rotate.base || 0) + k, next_at: st.rotate.since + (k + 1) * per,
      acts: poolLen > 1, why: poolLen > 1 ? null : 'single', done: null };
  }
  function giveDoc() {
    if (scene === 'givenull') return null;
    var p = pool4(st), md = st.mode || 'mix', users = {};
    USERS.forEach(function (u, i) { var id = endpoint(st, i); users[id] = (users[id] || 0) + 1; });
    var g6 = give6State(), files = function (ip) { return st.files.filter(function (f) { return f.ip === ip; }).length; };
    var host = DOMH ? { n: null, fam: 4, ip: null, host: DOMH } : { n: numOf(SRV), fam: 4, ip: SRV, host: null };
    var items = [{ n: host.n, fam: 4, ip: host.ip, acts: true, why: null, users: users[DOMH ? 'h' : SRV] || 0, pinned: st.pins[SRV] && !DOMH ? st.pins[SRV] : 0,
      files: files(DOMH ? AREC[0] : SRV), client: true }];
    if (DOMH) items[0].host = DOMH;
    st.give4.forEach(function (ip) {
      if (!DOMH && ip === SRV) return;
      var w = isHost(ip) ? 'host_dns' : why4(ip);
      if (w === null && st.dropDark !== false && st.dark[ip]) w = 'dark';
      items.push({ n: numOf(ip), fam: 4, ip: ip, acts: w === null, why: w, users: w === null ? users[ip] || 0 : 0, pinned: st.pins[ip] || 0, files: files(ip) });
    });
    if (st.give6) items.push({ n: numOf(st.give6), fam: 6, ip: st.give6, acts: g6.on, why: g6.why === 'off' ? 'off' : g6.why, users: g6.on ? USERS.length : 0, pinned: 0, files: 0 });
    items.sort(function (x, y) { return x.client ? -1 : y.client ? 1 : x.fam - y.fam || (x.n || 99) - (y.n || 99); });
    var darkRows = Object.keys(st.dark).filter(function (ip) { return !isHost(ip); }).map(function (ip) { return { n: numOf(ip), since: st.dark[ip].since }; });
    return { mode: md, mode_src: st.mode ? 'own' : 'default', v6: st.v6s || (st.give6 ? 'on' : 'off'), v6_src: st.v6s ? 'own' : 'auto', host: host,
      warn: scene === 'givedns' && p.length > 1 ? ['dns_unknown'] : [], items: items, seen: st.seen,
      drop_dark: st.dropDark !== false, dark: darkRows, quiet: [], learn: {}, noise: false, rotate: rotateDoc(p.length), next: null };
  }
  function mipDoc() {
    var gone = (st.in4 || []).filter(function (ip) { return !found4(ip); }), dw = directWhy();
    return { 'in': { all: st.in4 === null, list: st.in4 || [], gone: gone, active: !!st.in4 && gone.length < st.in4.length },
      in6: { all: st.in6 === null, list: st.in6 || [], none: !!st.in6 && !st.in6.length, gone: (st.in6 || []).filter(function (ip) { return !a6(ip); }) },
      give6: give6State(), exits: Object.keys(st.src).sort().map(function (id) { return { id: id, src: st.src[id], here: found4(st.src[id]) }; }),
      limits: [], primary: SRV, multi: st.v4.filter(function (a) { return a.found; }).length > 1, h4: null,
      direct: { ip: st.direct, on: !!st.direct && dw === null, why: dw }, out: st.out, back: '17 → 4',
      // REV-3315-b3 З-2: адрес маршрута не «для выхода», а выходы без своего адреса подключаются с него
      route_out: st.out && st.out.indexOf(SRV) < 0 && EXITS.filter(function (x) { return !st.src[x.id]; }).length ? { ip: SRV, ids: EXITS.filter(function (x) { return !st.src[x.id]; }).map(function (x) { return x.id; }) } : null };
  }
  function doc(refresh) {
    if (refresh) st.at = now();
    var v4 = st.v4.map(function (a) { return { ip: a.ip, local: a.local || a.ip, iface: a.iface, origin: a.origin, found: a.found, primary: a.primary, client: a.client, route_ok: a.route_ok, route: a.route, in_dns: a.in_dns,
      secondary: a.origin === 'manual' ? null : a.ip === IP2 }; });
    return { ok: true, addresses: v4, primary: SRV, client: DOMH || SRV, show: v4.map(function (a) { return a.ip; }), more: [], 'private': ['10.0.0.5'], v6: st.v6.length > 0,
      nat_wanted: false, nat_at: iso(st.at), checked_at: iso(st.at), ipv6_off: scene === 'c3',
      addresses6: st.v6.map(function (a) { return { ip: a.ip, iface: a.iface, prefix: a.prefix, deprecated: a.deprecated, dynamic: a.dynamic, valid_lft: a.valid_lft, route_ok6: a.route_ok6, echo6: a.echo6, in_dns: a.in_dns }; }),
      mip: mipDoc(), page: page(), give: giveDoc(), nums: scene === 'givenull' ? null : JSON.parse(JSON.stringify(st.nums)), ver: ver(),
      warnings: scene === 'givenull' ? [L('Выдачу по адресам прочитать не удалось: state.gateway.addresses.give — не объект.', 'The giving by addresses could not be read: state.gateway.addresses.give is not an object.')] : [] };
  }

  // ── ответы ─────────────────────────────────────────────────────────────────────────────────────────────────────────
  function json(status, d) { return Promise.resolve(new Response(JSON.stringify(d), { status: status, headers: { 'Content-Type': 'application/json' } })); }
  function no(text, code, data) { return json(409, { ok: false, error: text, code: code || 3, data: data || null }); }
  function confirm(items, yes) {
    if (!items.length || yes) return null;
    return no(L('Нужно подтверждение: ', 'Needs a confirmation: ') + items.join('; '), 3, { reason: 'confirm', need: 'confirm', consequences: items });
  }
  function exitsOf() { return base('/api/gw/exits', { method: 'GET', headers: { Accept: 'application/json' } }).then(function (r) { return r.json(); }).then(function (d) { return (d.exits || []).filter(function (x) { return x && x.id; }); }); }
  var srcDone = false, EXITS = [];                   // выходы IPv4 мока (для route_out и «Разнести»)
  function ready() {
    if (srcDone || scene === 'c1') return Promise.resolve();
    return exitsOf().then(function (ex) {
      srcDone = true;
      var v4 = ex.filter(function (x) { return String(x.host || '').indexOf(':') < 0; });
      EXITS = v4;
      if (v4[1]) st.src[v4[1].id] = IP2;                  // второй выход — с 203.0.113.11 (кадр Д4: «Хельсинки»)
    });
  }
  var names = function (ex, ids) { return ids.map(function (id) { var x = ex.filter(function (e) { return e.id === id; })[0]; return x ? x.name : id; }); };
  function write(path, method, body, dryQ) {
    var yes = !!body.yes;
    if (path === '/api/gw/addresses/spread' && body.dry) body.ver = body.ver || ver();   // прогон — без ver (как api)
    if (dryQ) body.ver = ver();                                                          // ?dry=1 — ver не нужен (как api)
    if (!body.ver) return json(400, { ok: false, error: L('Нужна версия адресов (ver): перечитайте страницу.', 'The version of the addresses (ver) is required: reload the page.'), code: 'ver_required' });
    if (body.ver !== ver()) return no(L('Адреса изменили в другом месте — перечитайте страницу.', 'The addresses were changed elsewhere — reload the page.'), 'object_changed');
    var c, ip = body.ip, list;
    if (path === '/api/gw/addresses/in') {
      list = body.all ? null : (body.ips || []);
      if (list && list.indexOf(SRV) < 0) return no(L('Клиенты подключаются на ' + SRV + ' (адрес для клиентов), а его нет в списке — устройства потеряют связь. Сначала смените адрес для клиентов.',
        'Clients connect to ' + SRV + ' (the client address), and it is not in the list — the devices would lose the connection. Change the client address first.'));
      var closing = st.v4.filter(function (a) { return a.in_dns && a.found && (st.in4 === null || st.in4.indexOf(a.ip) >= 0) && list && list.indexOf(a.ip) < 0; });
      c = confirm(closing.map(function (a) { return L('у домена панели ' + DOM + ' A-запись на ' + a.ip + ': на этом адресе панель и сайт перестанут открываться, а браузер может попасть именно туда',
        'the panel domain ' + DOM + ' has an A record on ' + a.ip + ': the panel and the site stop opening on this address, and the browser may go exactly there'); }), yes);
      if (c) return c;
      st.in4 = list;
      return json(200, { ok: true, 'in': mipDoc()['in'], text: list ? L('Подключения принимаются только на: ' + list.join(', ') + '.', 'Connections are taken only on: ' + list.join(', ') + '.') : L('Подключения принимаются на всех адресах.', 'Connections are taken on every address.'), warnings: [], ver: ver() });
    }
    if (path === '/api/gw/addresses/in6') {
      list = body.all ? null : body.none ? [] : (body.ips || []);
      var shut = st.v6.filter(function (a) { return (st.in6 === null || st.in6.indexOf(a.ip) >= 0) && list && list.indexOf(a.ip) < 0; }), items = [];
      shut.forEach(function (a) {
        if (st.aaaa.indexOf(a.ip) >= 0) items.push(L('у ' + DOM + ' есть AAAA-запись на ' + a.ip + ': устройства с IPv6 пойдут туда и не подключатся — удалите AAAA-запись или оставьте приём',
          DOM + ' has an AAAA record on ' + a.ip + ': devices with IPv6 go there and won’t connect — delete the AAAA record or keep accepting'));
        if (st.give6 === a.ip) items.push(L('IPv6 ' + a.ip + ' выдаётся строкой подписки: пока он не принимает подключения, строк IPv6 в подписке нет',
          'IPv6 ' + a.ip + ' is handed out as a subscription line: while it doesn’t accept connections there are no IPv6 lines in the subscription'));
      });
      c = confirm(items, yes);
      if (c) return c;
      st.in6 = list;
      return json(200, { ok: true, in6: mipDoc().in6, text: list === null ? L('IPv6: подключения принимаются на всех адресах.', 'IPv6: connections are taken on every address.') : !list.length ? L('IPv6: подключения не принимаются.', 'IPv6: no connections are taken.') : L('IPv6: подключения принимаются только на: ' + list.join(', ') + '.', 'IPv6: connections are taken only on: ' + list.join(', ') + '.'), warnings: [], ver: ver() });
    }
    // v3.3.7.17: роль адреса (mip.set_role), выдача сервера (mip.set_give, Ш9 drop_dark, Ш10 rotate) и Ш9 «Вернуть» (/back)
    if (path === '/api/gw/addresses/role') return role(body, yes, dryQ);
    if (path === '/api/gw/addresses/back') return backDark(body, yes, dryQ);
    if (path === '/api/gw/addresses/give' && !('ip6' in body)) return giveSet(body, yes, dryQ);
    if (path === '/api/gw/addresses/give') {
      ip = body.ip6;
      if (ip && ip.indexOf(':') < 0) return no(L('Выдача по адресам IPv4 — в следующем выпуске.', 'Giving out IPv4 addresses comes in the next release.'));
      c = confirm([ip ? L('VLESS Reality начнёт слушать и IPv6: xray перезапустится — открытые подключения VLESS и Hysteria2 переподключатся', 'VLESS Reality starts listening on IPv6 too: xray restarts — open VLESS and Hysteria2 connections reconnect')
        : L('VLESS Reality перестанет слушать IPv6: xray перезапустится — открытые подключения VLESS и Hysteria2 переподключатся', 'VLESS Reality stops listening on IPv6: xray restarts — open VLESS and Hysteria2 connections reconnect')], yes);
      if (c) return c;
      st.give6 = ip || null;
      return json(200, { ok: true, give6: give6State(), text: ip ? L('Готово: ' + ip + ' выдаётся дополнительной строкой подписки после строк IPv4 — у VLESS Reality, Hysteria2, WireGuard и AmneziaWG; файлы и QR — по-прежнему IPv4.', 'Done: ' + ip + ' goes as an extra subscription line after the IPv4 ones — for VLESS Reality, Hysteria2, WireGuard and AmneziaWG; files and QR codes stay on IPv4.')
        : L('Готово: строки IPv6 в подписке больше нет.', 'Done: the subscription has no IPv6 line any more.'), warnings: [], ver: ver() });
    }
    if (path === '/api/gw/addresses/direct') {
      if (ip) {
        var a = a4(ip);
        if (!a || !a.found) return no(L('Адреса ' + ip + ' на сервере нет.', 'The server has no address ' + ip + '.'));
        if (st.out && st.out.indexOf(ip) < 0) return no(L(ip + ' — не «для выхода»: сначала включите «Для выхода» у этого адреса.', ip + ' is not “for exits”: turn on “For exits” on this address first.'));
      }
      st.direct = ip || null;
      return json(200, { ok: true, direct: mipDoc().direct, text: ip ? L('«Напрямую» — с ' + ip + ': сайты видят ' + ip + '.', '“Direct” goes from ' + ip + ': sites see ' + ip + '.') : L('«Напрямую» — с адреса маршрута ' + SRV + '.', '“Direct” goes from the route address ' + SRV + '.'), warnings: [], ver: ver() });
    }
    if (path === '/api/gw/addresses/out') {
      return exitsOf().then(function (ex) {
        var on = !!body.on, cur = st.out === null ? st.v4.filter(function (a) { return a.found; }).map(function (a) { return a.ip; }) : st.out.slice();
        if (on) { if (st.out !== null && cur.indexOf(ip) < 0) cur.push(ip); st.out = st.out === null ? null : cur;
          return json(200, { ok: true, out: st.out, direct: mipDoc().direct, moved: [], text: L('Готово: с ' + ip + ' можно ходить «напрямую» и к выходам.', 'Done: “direct” and exits can go from ' + ip + '.'), warnings: [], ver: ver() }); }
        var dHere = st.direct === ip || (!st.direct && ip === SRV);
        var exHere = ex.filter(function (x) { return String(x.host || '').indexOf(':') < 0 && (st.src[x.id] === ip || (!st.src[x.id] && ip === SRV)); }).map(function (x) { return x.id; });
        var others = cur.filter(function (x) { var a = a4(x); return x !== ip && a && a.found && a.route_ok; });
        var to = st.direct && st.direct !== ip && others.indexOf(st.direct) >= 0 ? st.direct : others[0];
        if ((dHere || exHere.length) && !to) return no(L('Переносить некуда: другого адреса «для выхода» с путём наружу нет.', 'Nowhere to move: no other “for exits” address with a way out.'));
        var items = [];
        if (dHere) items.push(L('«напрямую» перейдёт на ' + to + ': сайты будут видеть ' + to, '“direct” moves to ' + to + ': sites will see ' + to));
        if (exHere.length) items.push(L('выходы ' + names(ex, exHere).join(', ') + ' будут подключаться с ' + to, 'the exits ' + names(ex, exHere).join(', ') + ' will connect from ' + to));
        if (items.length && ip === SRV) items.push(L('собственный трафик сервера (обновления, бот) останется на адресе маршрута ' + SRV, 'the server’s own traffic (updates, the bot) stays on the route address ' + SRV));
        c = confirm(items, yes);
        if (c) return c;
        if (dHere) st.direct = to;
        exHere.forEach(function (id) { st.src[id] = to; });
        st.out = cur.filter(function (x) { return x !== ip; });
        return json(200, { ok: true, out: st.out, direct: mipDoc().direct, moved: exHere, text: L('Готово: «для выхода» у ' + ip + ' выключено.', 'Done: “for exits” is off on ' + ip + '.'), warnings: [], ver: ver() });
      });
    }
    if (path === '/api/gw/addresses/exit') {
      if (ip === 'main') delete st.src[body.id];
      else {
        var b = a4(ip);
        if (!b || !b.found) return no(L('Адреса ' + ip + ' на сервере нет.', 'The server has no address ' + ip + '.'));
        if (st.out && st.out.indexOf(ip) < 0) return no(L(ip + ' — не «для выхода».', ip + ' is not “for exits”.'));
        st.src[body.id] = ip;
      }
      return json(200, { ok: true, ids: [body.id], src: ip, text: ip === 'main' ? L('Готово: выходов — 1, подключаются по маршруту системы (основной адрес).', 'Done: exits — 1, connect by the system’s route (the main address).') : L('Выход подключается с ' + ip + '.', 'The exit connects from ' + ip + '.'), warnings: [], ver: ver() });
    }
    if (path === '/api/gw/addresses/spread') {
      // F12б: выходам IPv4 без своего адреса — адреса «для выхода» (найдены, с путём наружу) по кругу
      var outs = (st.out === null ? st.v4.map(function (x) { return x.ip; }) : st.out).filter(function (x) { var a = a4(x); return a && a.found && a.route_ok; });
      if (outs.length < 2) return no(L('Разносить некуда: адресов «для выхода» на сервере сейчас меньше двух (' + outs.join(', ') + '). Добавьте серверу адрес или включите «Для выхода» у другого.',
        'Nowhere to spread: the server has fewer than two “for exits” addresses now (' + outs.join(', ') + '). Add an address to the server or turn on “For exits” on another one.'));
      var loose = EXITS.filter(function (x) { return !st.src[x.id]; }), plan = {};
      if (!loose.length) return json(200, { ok: true, dry: false, moves: [], skipped: [], consequences: [], flushed: [], text: L('Разносить нечего: у каждого выхода уже свой адрес. Разнести заново — сначала верните выходам адрес маршрута: {back}.', 'Nothing to spread: every exit has an address of its own already. To spread them anew, first give the exits the route address back: {back}.'), warnings: [], ver: ver() });
      loose.forEach(function (x, i) { var to = outs[i % outs.length]; (plan[to] = plan[to] || []).push(x); });
      var cons = Object.keys(plan).map(function (to) { return L('выходы ' + plan[to].map(function (x) { return x.name; }).join(', ') + ' будут подключаться с ' + to, 'the exits ' + plan[to].map(function (x) { return x.name; }).join(', ') + ' will connect from ' + to); })
        .concat([L('сайты по-прежнему видят адреса выходов: меняется только адрес, с которого сервер подключается к выходам', 'sites still see the addresses of the exits: only the address the server connects to the exits from changes')]);
      if (body.dry) return json(200, { ok: true, dry: true, moves: [], skipped: [], consequences: cons, flushed: [], text: '', warnings: [], ver: ver() });
      c = confirm(cons, yes);
      if (c) return c;
      var moves = [];
      Object.keys(plan).forEach(function (to) { plan[to].forEach(function (x) { st.src[x.id] = to; moves.push({ id: x.id, src: to, kind: x.kind }); }); });
      return json(200, { ok: true, dry: false, moves: moves, skipped: [], consequences: cons, flushed: [], text: L('Готово: выходов — ' + moves.length + ', разнесены по адресам.', 'Done: ' + moves.length + ' exits spread over the addresses.'), warnings: [], ver: ver() });
    }
    if (path === '/api/gw/addresses/reset') {
      c = confirm(st.give6 ? [L('VLESS Reality перестанет слушать IPv6: xray перезапустится — открытые подключения VLESS и Hysteria2 переподключатся', 'VLESS Reality stops listening on IPv6: xray restarts — open VLESS and Hysteria2 connections reconnect')] : [], yes);
      if (c) return c;
      st.out = null; st.direct = null; st.give6 = null; st.give4 = []; st.mode = null; st.v6s = null;
      return json(200, { ok: true, text: L('Готово: «для выхода», «напрямую» и строка IPv6 сброшены; приём не менялся.', 'Done: “for exits”, “direct” and the IPv6 line are reset; accepting is as it was.'), warnings: [], ver: ver() });
    }
    return json(404, { ok: false, error: 'not found' });
  }

  function refuse(text, reason) { return no(text, 3, { reason: reason, back: 'kaskadctl gw addresses reset' }); }
  function filesOn(ip) {
    var fs = st.files.filter(function (f) { return f.ip === ip || (DOMH && isHost(ip) && isHost(f.ip)); });
    return fs.map(function (f) { return { device: f.device, user: { id: USERS[f.user], name: uname(f.user) }, kinds: f.kinds, via: 'file' }; });
  }
  function done(res, d, conf, yes, dryQ, data) {
    if (dryQ) return json(200, { ok: true, dry: true, ver: ver(), changes: d, confirm: conf });
    if (conf.length && !yes) return no(L('Нужно подтверждение: ', 'Needs a confirmation: ') + conf.join('; '), 3, Object.assign({ reason: 'confirm', need: 'confirm', consequences: conf }, data || {}));
    res();
    return null;
  }
  function role(body, yes, dryQ) {
    var ip = String(body.ip || ''), r = body.role, v6 = ip.indexOf(':') >= 0;
    if (['give', 'reserve', 'off'].indexOf(r) < 0) return json(400, { ok: false, error: L('Неверное поле «role».', 'Invalid field “role”.'), code: 2, data: { reason: 'field', field: 'role' } });
    var a = v6 ? a6(ip) : a4(ip), here = v6 ? !!a : !!a && a.found;
    if (r !== 'give' && isHost(ip)) return refuse(L('Это адрес для клиентов — сначала выберите другой в «Шлюзе».', 'This is the client address — pick another one in “Gateway” first.'), 'host_role');
    if (r === 'off' && (v6 ? st.panel6 : st.panel4).indexOf(ip) >= 0) {
      return refuse(L('Через ' + ip + ' сейчас открыта панель управления — выключить приём на нём нельзя.', 'The control panel is currently open on ' + ip + ' — listening on it cannot be turned off.'), 'panel_lock');
    }
    var accepted = v6 ? st.in6 === null || st.in6.indexOf(ip) >= 0 : acc4(ip);
    if ((r === 'give' || (r === 'reserve' && !accepted)) && !here) return refuse(L('Адреса ' + ip + ' нет на сервере. Есть: ', ip + ' is not on this server. There are: ') + st.v4.filter(function (x) { return x.found; }).map(function (x) { return x.ip; }).join(', ') + '.', 'address_not_here');
    if (r === 'give' && !v6 && a.route_ok !== true && !isHost(ip)) return refuse(L('Ответы с ' + ip + ' уходят другим путём — выдавать его нельзя.', 'Replies from ' + ip + ' leave another way — it can’t be given.'), 'no_route');
    if (r === 'give' && v6 && (a.deprecated || !a.route_ok6 || (a.echo6 && a.echo6 !== ip))) return refuse(L('Этот IPv6 выдавать нельзя: ' + ip + '.', 'This IPv6 can’t be given: ' + ip + '.'), a.deprecated ? 'deprecated' : !a.route_ok6 ? 'no_route6' : 'echo_other');
    var before = snap(), after = snap(), conf = [], data = null;
    if (!v6) {
      if (r === 'give') { if (after.give4.indexOf(ip) < 0) after.give4.push(ip); if (after.in4 && after.in4.indexOf(ip) < 0) after.in4.push(ip); }
      else { after.give4 = after.give4.filter(function (x) { return x !== ip; }); if (r === 'off') after.in4 = (after.in4 || st.v4.filter(function (x) { return x.found; }).map(function (x) { return x.ip; })).filter(function (x) { return x !== ip; });
        else if (after.in4 && after.in4.indexOf(ip) < 0) after.in4.push(ip); }
    }
    if (r !== 'give') {
      var on = (v6 ? st.give6 === ip : st.give4.indexOf(ip) >= 0) || (r === 'off' && accepted) ? filesOn(ip) : [];
      if (on.length) { conf.push(L('На адресе ' + (numOf(ip) || ip) + ' ещё ' + on.length + ' устр. с файлами. Им нужно выдать заново', 'Address ' + (numOf(ip) || ip) + ' still has ' + on.length + ' device(s) with files. They need new settings')); data = { devices: on.slice(0, 20), more: Math.max(0, on.length - 20) }; }
      if (r === 'off' && a && a.in_dns && !v6) conf.push(L('у домена панели ' + DOM + ' A-запись на ' + ip + ': на этом адресе панель и сайт перестанут открываться', 'the panel domain ' + DOM + ' has an A record on ' + ip + ': the panel and the site stop opening on this address'));
    }
    if (v6 && ((r === 'give') !== !!st.give6) && (r === 'give' || st.give6 === ip)) conf.unshift(L('VLESS Reality ' + (r === 'give' ? 'начнёт' : 'перестанет') + ' слушать IPv6: xray перезапустится', 'VLESS Reality ' + (r === 'give' ? 'starts' : 'stops') + ' listening on IPv6: xray restarts'));
    var d = v6 ? { addr: [], reissue: r === 'off' ? filesOn(ip).map(function (x) { return Object.assign({}, x, { hard: true }); }) : [] } : changesOf(before, after);
    var refused = done(function () {
      if (v6) {
        if (r === 'give') { st.give6 = ip; giveNum(ip); if (st.in6 && st.in6.indexOf(ip) < 0) st.in6.push(ip); }
        else { if (st.give6 === ip) st.give6 = null; if (r === 'off') st.in6 = (st.in6 || st.v6.map(function (x) { return x.ip; })).filter(function (x) { return x !== ip; }); }
      } else {
        st.give4 = after.give4; st.in4 = after.in4;
        if (r === 'off') {
          var curOut = st.out === null ? st.v4.filter(function (x) { return x.found; }).map(function (x) { return x.ip; }) : st.out.slice();
          st.out = curOut.filter(function (x) { return x !== ip; });
          var fb = st.out.filter(function (x) { var ax = a4(x); return ax && ax.found && ax.route_ok && acc4(x); })[0] || null;
          if (st.direct === ip) st.direct = fb;
        }
        if (r === 'give') { if (!DOMH && st.give4.indexOf(SRV) < 0) st.give4.unshift(SRV); if (!DOMH) giveNum(SRV); giveNum(ip); }
      }
    }, d, conf, yes, dryQ, data);
    if (refused) return refused;
    var word = { give: L('«принимать и выдавать»', '“accept and give”'), reserve: L('«только принимать» (резерв)', '“accept only” (reserve)'), off: L('«не принимать»', '“do not accept”') }[r];
    return json(200, { ok: true, ip: ip, role: r, n: numOf(ip), warnings: [], text: L('Готово: ' + ip + ' — ' + word + '.', 'Done: ' + ip + ' — ' + word + '.'), changes: d, ver: ver(), xray_after: false });
  }
  function backDark(body, yes, dryQ) {
    var ip = String(body.ip || '');
    if (!ip || ip.length > 64) return json(400, { ok: false, error: L('Неверное поле «ip».', 'Invalid field “ip”.'), code: 2, data: { reason: 'field', field: 'ip' } });
    if (!st.dark[ip]) return no(L('Адрес ' + ip + ' не убран сторожем «замолчал».', 'Address ' + ip + ' is not hidden by the watchdog.'), 3, { reason: 'not_dark', ip: ip });
    var before = snap(), after = snap();
    delete after.dark[ip];
    var d = changesOf(before, after), conf = [];
    if (d.reissue.length) conf.push(L('Выдача сменится: ', 'The give changes: ') + L(d.reissue.length + ' устр. с файлами ждут новых настроек', d.reissue.length + ' device(s) with files wait for new settings'));
    var refused = done(function () { delete st.dark[ip]; }, d, conf, yes, dryQ, null);
    if (refused) return refused;
    return json(200, { ok: true, ip: ip, n: numOf(ip), warnings: [], text: L('Готово: адрес ' + ip + ' возвращён в выдачу (48 ч без снятия сторожем).', 'Done: address ' + ip + ' restored to issuance (48 h watchdog grace).'), changes: d, ver: ver() });
  }
  function giveSet(body, yes, dryQ) {
    if ('drop_dark' in body) {
      if ('mode' in body || 'v6' in body || 'ip6' in body || 'rotate' in body || typeof body.drop_dark !== 'boolean') {
        return json(400, { ok: false, error: L('Неверное поле «drop_dark».', 'Invalid field “drop_dark”.'), code: 2, data: { reason: 'field', field: 'drop_dark' } });
      }
      var ddBefore = snap(), ddAfter = snap();
      ddAfter.dropDark = body.drop_dark;
      var ddCh = changesOf(ddBefore, ddAfter), ddConf = [];
      if (ddCh.reissue.length) ddConf.push(L('Выдача сменится: ', 'The give changes: ') + L(ddCh.reissue.length + ' устр. с файлами ждут новых настроек', ddCh.reissue.length + ' device(s) with files wait for new settings'));
      var ddRef = done(function () { st.dropDark = body.drop_dark; }, ddCh, ddConf, yes, dryQ, null);
      if (ddRef) return ddRef;
      return json(200, { ok: true, drop_dark: st.dropDark, warnings: [], text: st.dropDark ? L('Готово: замолчавшие адреса убираются из выдачи.', 'Done: silent addresses are hidden from issuance.') : L('Готово: замолчавшие адреса остаются в выдаче.', 'Done: silent addresses stay in issuance.'), changes: ddCh, ver: ver(), xray_after: false });
    }
    var m = body.mode, v = body.v6, hasRot = Object.prototype.hasOwnProperty.call(body, 'rotate'), rot = body.rotate, MODES = ['one', 'mix', 'all'];
    if (m === undefined && v === undefined && !hasRot) return json(400, { ok: false, error: L('Укажите режим или «Строки IPv6».', 'Give a mode or “IPv6 rows”.'), code: 2, data: { reason: 'field', field: 'mode' } });
    if (m !== undefined && MODES.indexOf(m) < 0) return json(400, { ok: false, error: L('Неверное поле «mode».', 'Invalid field “mode”.'), code: 2, data: { reason: 'field', field: 'mode' } });
    if (hasRot && rot !== null && !(typeof rot === 'number' && Math.floor(rot) === rot && rot >= 1 && rot <= 90)) {
      return json(400, { ok: false, error: L('Неверное поле «rotate» (1..90 или null).', 'Invalid field “rotate” (1..90 or null).'), code: 2, data: { reason: 'field', field: 'rotate' } });
    }
    var before = snap(), after = snap();
    if (m !== undefined) after.mode = m;
    var d = changesOf(before, after), conf = [];
    if (d.reissue.length) conf.push(L('Выдача сменится: ', 'The give changes: ') + L('подписки ' + d.addr.length + ' пользователей переедут на другой адрес при обновлении (до 12 ч); ', 'subscriptions of ' + d.addr.length + ' users move to another address on refresh (up to 12 h); ') + L(d.reissue.length + ' устр. с файлами ждут новых настроек', d.reissue.length + ' device(s) with files wait for new settings'));
    if (hasRot && rot === null && st.rotate && (st.rotate.base || 0) >= 1) {
      conf.push(L('Смена адреса подписки сейчас активна: часть подписок ещё переезжает на текущий адрес.', 'Subscription address rotation is active: some subscriptions are still moving to the current address.'));
    }
    var refused = done(function () {
      if (m !== undefined) st.mode = m;
      if (v === 'auto') st.v6s = null; else if (v !== undefined) st.v6s = v;
      if (hasRot) st.rotate = rot === null ? null : { every_d: rot, since: now(), base: st.rotate ? (st.rotate.base || 0) : 0 };
    }, d, conf, yes, dryQ, null);
    if (refused) return refused;
    // словами, как ядро (gw_give.mode.*), а не кодами: мок идёт в снимки (REV-3317-Sh7a П-6)
    var mw = { one: L('один адрес', 'one address'), mix: L('микс по пользователям', 'mix by users'), all: L('все списком', 'all listed') }[st.mode || 'mix'];
    var vw = (st.v6s || (st.give6 ? 'on' : 'off')) === 'on' ? L('у всех', 'for everyone') : L('только где включено', 'only where enabled');
    var resDoc = { ok: true, mode: st.mode || 'mix', v6: st.v6s || (st.give6 ? 'on' : 'off'), warnings: [], text: L('Готово: выдача — ' + mw + ' · строки IPv6 — ' + vw + '.', 'Done: the give is ' + mw + ' · IPv6 rows — ' + vw + '.'), changes: d, ver: ver(), xray_after: false };
    if (hasRot) resDoc.rotate = rotateDoc(pool4(st).length);
    return json(200, resDoc);
  }

  // обрыв: fetch отклоняется, как у браузера при разорванном соединении (app.js: ApiError «нет связи», code "net")
  var downUntil = 0, dropGets = 0, afterWarn = false;
  var cut = function () { return Promise.reject(new TypeError('Failed to fetch')); };
  var DROPS = { drop: 1, dropget: 1, down: 1, empty: 1, after: 1 };
  function afterWrite(r, body) {
    if (!DROPS[scene] || body.dry || !r || r.status !== 200) { return r; }
    if (scene === 'dropget') { dropGets = 1; return r; }
    if (scene === 'empty') { return new Response('', { status: 200 }); }
    if (scene === 'after') {
      afterWarn = true; downUntil = Date.now() + 1500;
      return r.json().then(function (d) { d.xray_after = true; return new Response(JSON.stringify(d), { status: 200, headers: { 'Content-Type': 'application/json' } }); });
    }
    downUntil = Date.now() + (scene === 'down' ? 15000 : 1500);
    return cut();
  }

  // q07: VLESS uTLS fingerprint + ALPN mock state (merges into base /api/gw/inbounds/vless/settings)
  var VLESS_FPS = ['safari', 'chrome', 'firefox', 'ios', 'android', 'edge', '360', 'qq', 'random', 'randomized', 'randomizednoalpn'];
  var VLESS_ALPNS = ['http/1.1', 'h2', 'h2,http/1.1'];
  var VLESS_PROTO_FIELDS = ['port', 'proto', 'mtu', 'tls', 'net', 'net_proto', 'h3', 'on443', 'force', 'safe'];
  var vlessSt = { fp: 'chrome', alpn: 'http/1.1', ver: 1, baseVer: null, verStr: null };
  function vlessCurVer() { return vlessSt.verStr || ('vl-' + vlessSt.ver); }
  function vlessDoc() {
    return { ok: true, kind: 'vless', port: 443, fp: vlessSt.fp, fp_choices: VLESS_FPS.slice(), fp_default: 'safari', fp_random: ['random', 'randomized', 'randomizednoalpn'],
      alpn: vlessSt.alpn, alpn_choices: VLESS_ALPNS.slice(), ver: vlessCurVer(), warnings: [] };
  }
  function vlessPut(body, dry) {
    if (!dry && !body.ver) return json(400, { ok: false, error: L('Нужна версия настроек (ver).', 'Settings version (ver) is required.'), code: 'ver_required' });
    if (!dry && body.ver !== vlessCurVer()) return no(L('Настройки VLESS изменились в другом месте — перечитайте страницу.', 'VLESS settings changed elsewhere — reload the page.'), 'object_changed');
    if (body.fp !== undefined && VLESS_FPS.indexOf(body.fp) < 0) return json(400, { ok: false, error: L('Неверный отпечаток uTLS.', 'Invalid uTLS fingerprint.'), code: 2, data: { field: 'fp' } });
    if (body.alpn !== undefined && VLESS_ALPNS.indexOf(body.alpn) < 0) return json(400, { ok: false, error: L('Неверное значение ALPN.', 'Invalid ALPN value.'), code: 2, data: { field: 'alpn' } });
    if (dry) {
      var changed = {}, fp = body.fp || vlessSt.fp, alpn = body.alpn || vlessSt.alpn;
      if (fp !== vlessSt.fp) changed.fp = { old: vlessSt.fp, new: fp };
      if (alpn !== vlessSt.alpn) changed.alpn = { old: vlessSt.alpn, new: alpn };
      var plan = { kind: 'vless', title: 'VLESS', changed: changed, need_yes: false, warnings: [],
        reissue: { hard: [], soft: Object.keys(changed).length ? vlessSt.devices || [] : [] } };
      return json(200, Object.assign({ ok: true, dry: true, ver: vlessCurVer(), fp: fp, alpn: alpn, plan: plan }, plan));
    }
    if (body.fp !== undefined) vlessSt.fp = body.fp;
    if (body.alpn !== undefined) vlessSt.alpn = body.alpn;
    vlessSt.ver += 1;
    vlessSt.verStr = 'vl-' + vlessSt.ver;
    return json(200, Object.assign(vlessDoc(), { changed: true, reissue: true,
      text: L('Готово: uTLS — ' + vlessSt.fp + ', ALPN — ' + vlessSt.alpn + '.', 'Done: uTLS — ' + vlessSt.fp + ', ALPN — ' + vlessSt.alpn + '.') }));
  }

  M.fetch = function (url, init) {
    var u = new URL(String(url), location.href), path = u.pathname.replace(/^.*?\/api\//, '/api/'), method = ((init && init.method) || 'GET').toUpperCase();
    if (path === '/api/gw/inbounds/vless/settings') {
      if (method === 'GET') {
        return Promise.resolve(base(url, init)).then(function (r) {
          if (!r || !r.ok) return json(200, vlessDoc());
          return r.json().then(function (d) {
            if (d && Array.isArray(d.devices)) vlessSt.devices = d.devices;
            if (d && d.ver) {
              if (vlessSt.baseVer !== d.ver) { vlessSt.baseVer = d.ver; vlessSt.verStr = d.ver; }
              else if (vlessSt.verStr) d.ver = vlessSt.verStr;
            }
            return json(r.status, Object.assign({}, d, {
              fp: vlessSt.fp, fp_choices: VLESS_FPS.slice(), fp_default: 'safari', fp_random: ['random', 'randomized', 'randomizednoalpn'],
              alpn: vlessSt.alpn, alpn_choices: VLESS_ALPNS.slice()
            }));
          });
        }, function () { return json(200, vlessDoc()); });
      }
      if (method === 'PUT') {
        var vb = {};
        try { vb = init && init.body ? JSON.parse(init.body) : {}; } catch (e) { vb = {}; }
        var hasFpAlpn = vb.fp !== undefined || vb.alpn !== undefined;
        var hasProto = VLESS_PROTO_FIELDS.some(function (k) { return vb[k] !== undefined; });
        if (hasFpAlpn && !hasProto) return vlessPut(vb, vb.dry === true || /^(1|true|yes|on)$/i.test(u.searchParams.get('dry')));
        var fwdInit = init;
        if (vlessSt.baseVer && vb.ver && vb.ver === vlessSt.verStr && vb.ver !== vlessSt.baseVer) {
          fwdInit = Object.assign({}, init, { body: JSON.stringify(Object.assign({}, vb, { ver: vlessSt.baseVer })) });
        }
        return Promise.resolve(base(url, fwdInit)).then(function (r) {
          if (!r || !r.ok) return r;
          return r.json().then(function (d) {
            var isDry = !!vb.dry || u.searchParams.get('dry') === '1';
            if (!isDry && vb.fp !== undefined && VLESS_FPS.indexOf(vb.fp) >= 0) vlessSt.fp = vb.fp;
            if (!isDry && vb.alpn !== undefined && VLESS_ALPNS.indexOf(vb.alpn) >= 0) vlessSt.alpn = vb.alpn;
            if (!isDry && d && d.ver) { vlessSt.baseVer = d.ver; vlessSt.verStr = d.ver; }
            return json(r.status, Object.assign({}, d, {
              fp: isDry && vb.fp !== undefined ? vb.fp : vlessSt.fp,
              alpn: isDry && vb.alpn !== undefined ? vb.alpn : vlessSt.alpn
            }));
          });
        });
      }
    }
    if (scene === 'c10' && method === 'GET' && path === '/api/gw') {
      return base(url, init).then(function (r) { return r.json().then(function (d) { d.enabled = false; return new Response(JSON.stringify(d), { status: r.status, headers: { 'Content-Type': 'application/json' } }); }); });
    }
    if (EX6 && method === 'GET' && path === '/api/gw/exits') {
      return base(url, init).then(function (r) { return r.json().then(function (d) {
        var x = (d.exits || []).filter(function (e) { return e && e.proto === 'vless'; })[0];
        if (x) d.exits.push(Object.assign({}, x, { id: 'e-5e6d7c8b9a', index: (d.exits || []).length + 1, host: '2001:db8:50::7', name: L('Стокгольм', 'Stockholm'),
          where: 'VLESS · 2001:db8:50::7', named: true, devices: 0 }));
        return new Response(JSON.stringify(d), { status: r.status, headers: { 'Content-Type': 'application/json' } }); }); });
    }
    if (path.indexOf('/api/gw/addresses') !== 0) return base(url, init);
    if (method === 'GET' && path === '/api/gw/addresses') {
      if (scene === 'c8') return new Promise(function () { /* загрузка — ответа нет */ });
      if (Date.now() < downUntil) return cut();
      if (dropGets > 0) { dropGets -= 1; return cut(); }
      if (scene === 'c9') return new Promise(function (ok) { setTimeout(function () { ok(json(500, { ok: false, error: L('Сервер не ответил вовремя. Попробуйте позже.', 'The server didn’t respond in time. Try again later.'), code: 1 })); }, 300); });
      var refresh = u.searchParams.get('refresh') === '1';
      return ready().then(function () { return new Promise(function (ok) { setTimeout(function () {
        var d = doc(refresh);
        if (afterWarn) { var wx = L('xray не перезапустился после последнего изменения адресов: Job for kaskad-gw-xray.service failed. Сборщик повторит сам; если xray откажет снова — это будет в ленте событий.',
          'xray didn’t restart after the last change of the addresses: Job for kaskad-gw-xray.service failed. The collector will retry by itself; if xray refuses again, it will be in the event feed.'); d.warnings = [wx, wx]; }
        ok(json(200, d)); }, refresh ? 700 : 200); }); });
    }
    var body = {};
    try { body = init && init.body ? JSON.parse(init.body) : {}; } catch (e) { body = {}; }
    var dryQ = u.searchParams.get('dry') === '1';
    return ready().then(function () { return write(path, method, body, dryQ); }).then(function (r) { return afterWrite(r, dryQ ? { dry: true } : body); });
  };
})(window);
