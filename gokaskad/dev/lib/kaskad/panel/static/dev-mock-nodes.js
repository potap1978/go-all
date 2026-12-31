/* Kaskad NODE-W1 — демо «Нод выхода» и окна «Добавить ноду выхода» для ?mock=1 (поверх dev-mock.js): GET /api/gw/nodes
   (форма kaskad.panel.nodes: строки flow.public + step, progress, access, ring; add — идущее добавление), сессия
   добавления POST /api/gw/nodes/add, add/state, add/answer, add/password (text/plain «sid\nпароль»), add/cancel, у ноды —
   /retry, /access (один раз), DELETE (?keep_exits=1 | ?mode=purge — «удаляется» ~12 с) и часть U: GET /caps, POST /exits
   {product, addr}, DELETE /exits/<id>[?local=1], PATCH {name?, tags?} (NODE-W5: название и теги). Только для проверки вида без сервера (снимки, детектор). Пароль мок не хранит:
   «wrong» — отказ входа, любой другой — вход. Ход установки — по времени от «Поставить» (кольцо 5 этапов, web.stage).
   Сцены — параметром адреса nodes=:
     1        две ноды: готовая (goAmnezia pro + goVLESS, три выхода) и ставится сейчас (этап 3)
     fail     как 1, третья — «не поставилась» на этапе 2 (красный сегмент, «Проверить снова»)
     refuse   новая сессия: проба отказывает (мало памяти) — отказ с кодом на шаге «Что ставим»
     busy     добавление уже идёт из другого окна (POST add — 409 busy)
     ufw      на ноде включён ufw с limit 22 — предупреждения шага «Что ставим»
     take     на ноде уже стоит goAmnezia pro 1.0.14 — шаг «Что ставим» с «Взять выходы с установленного»
     nov6     как 1, но у сервера goKaskad K-3 нет IPv6 (facts.kaskad_v6 и kaskad_v6 списка — false): предупреждение на шаге
              «Что ставим» с «Только IPv4», в блоке «Ноды выхода», в «Группах» и на этапе «Выходы» мастера
     retake   NODE-RETAKE: нода подключена к другому goKaskad K-3 — после входа вопрос «Забрать её?» («Забрать ноду» / «Отмена»)
     u        как 1; у готовой ноды второй IPv6 (выдать выход goAmnezia pro на нём — отказ feature:addr6), она взята
              с продукта (без «Удалить всё с ноды»), вход goKaskad K-3 не пускает (плашка Н-64), удаление выхода — нода не отвечает
     same     как 1; адрес готовой ноды (192.0.2.10) в окне «Добавить ноду выхода» — отказ по записи goKaskad K-3 до входа
              (E_PRODUCT_PRESENT, «Удалить ноду»; стенд r23 §5e)
     12       NODE-W5: двенадцать готовых нод с названиями и тегами (16 тегов — выбор тега списком), две — без названия
     hdr      NODE-HDR: одна нода ставится, стоит на этапе 3 (время не идёт), название в 30 знаков — метка шапки
     hdr2     как hdr и вторая нода «удаляется» (отметка сервера deleting) — «Ноды: 2 в работе» и список
     hdrbad   одна нода «не поставилась», её установку видели (память панели в localStorage) — «нужна помощь»
     hdrmix   как hdr и ещё нода, как hdrbad — «Ноды: 1 в работе · 1 нужна помощь»
   Без сцены — нод нет. Адреса — 192.0.2.x, домены — example.com.
   Мастер (setup/index.html?mock=1, NODE-WZ) берёт те же ответы: его адреса api/setup/ux/nodes… — это /api/gw/nodes…
   панели (kaskad.setup.web зовёт её же обработчики); выходы готовых нод — в ответе шага exits мастера (source: node).
   M.nodesDemo('clear' | 'run' | 'done' | 'fail' | 'refused' | 'nov6') — сцены панели просмотра мастера: нод нет | одна ставится
   (этап 2) | одна готова (два выхода) | одна не поставилась; 'refused' — отказ до установки (Н-99: E_PKG_CHECKSUM, выходов
   нет); 'nov6' — готовая нода с выходом по IPv6, а у сервера goKaskad K-3 IPv6 нет (kaskad_v6 списка — false). */
(function (g) {
  'use strict';
  var M = g.KASKAD_MOCK || g.KASKAD_SETUP_MOCK;
  if (!M || !M.fetch) { return; }
  var Q = new URLSearchParams(location.search);
  var scene = Q.get('nodes') || '';
  var base = M.fetch;
  var EN = function () { return typeof document !== 'undefined' && document.documentElement.lang === 'en'; };
  var ML = function (ru, en) { return EN() ? en : ru; };
  var FINAL = ['started', 'refused', 'cancelled', 'failed', 'lost'];
  function now() { return Date.now() / 1000; }
  function json(status, doc) { return Promise.resolve(new Response(JSON.stringify(doc), { status: status, headers: { 'Content-Type': 'application/json' } })); }
  function fail(status, text, code, data) { return json(status, { ok: false, error: text, code: code, data: data || { reason: code } }); }
  function later(ms, fn) { return new Promise(function (res) { setTimeout(function () { res(fn()); }, ms); }); }
  function hex(n) { var s = ''; while (s.length < n) s += Math.floor(Math.random() * 16).toString(16); return s; }
  var SEQ = 0x1a2b3c4d;
  function nid() { SEQ += 0x111; return 'n-' + ('00000000' + SEQ.toString(16)).slice(-8); }

  // ход установки ноды по времени от t0 (с): этапы как web.stage — передача 6 с, установка 8 с, выходы 3 с, связь 3 с
  function ringOf(n) {
    var e = typeof n.freeze === 'number' ? n.freeze : now() - n.t0, ex = n.exits.length;
    if (n.fail) return { stage: 2, stage_part: 0.4, error: true, fact: ML('Установка остановилась', 'The installation stopped'), since: n.t0 };
    if (n.legDown) return { stage: 5, stage_part: 1, error: true, fact: ML('Готово, выходов: ' + ex, 'Done, exits: ' + ex), since: n.t0 };
    if (e < 6) { var mb = Math.round(e / 6 * 38); return { stage: 2, stage_part: Math.round(e / 6 * 1000) / 1000, error: false, fact: ML('Передано ' + mb + ' из 38 МБ', 'Sent ' + mb + ' of 38 MB'), since: n.t0 }; }
    if (e < 14) { var i = Math.min(11, Math.floor((e - 6) / 8 * 12)); return { stage: 3, stage_part: Math.round(i / 12 * 1000) / 1000, error: false, fact: ML('шаг продукта ' + i + ' из 12', 'product step ' + i + ' of 12'), since: n.t0 }; }
    if (e < 17) return { stage: 4, stage_part: 0, error: false, fact: ML('Добавляю выходы в пул', 'Adding the exits to the pool'), since: n.t0 };
    if (e < 20) return { stage: 5, stage_part: 0, error: false, fact: ML('Проверяю связь через выходы: ' + ex, 'Checking the connection through the exits: ' + ex), since: n.t0 };
    return { stage: 5, stage_part: 1, error: false, fact: ML('Готово, выходов: ' + ex, 'Done, exits: ' + ex), since: n.t0 };
  }
  function stepOf(n) {
    var r = ringOf(n);
    if (n.fail) return { step: 'failed', state: 'failed' };
    if (n.legDown) return { step: n.shown ? 'done' : 'access', state: 'leg_down' };
    if (r.stage === 2) return { step: 'transfer', state: 'transfer' };
    if (r.stage === 3) return { step: 'wait', state: 'installing', progress: { index: Math.round(r.stage_part * 12), total: 12, name: 'install' } };
    if (r.stage === 4) return { step: 'exits', state: 'binding' };
    if (r.stage_part < 1) return { step: 'exits', state: 'legs' };
    return { step: n.shown ? 'done' : 'access', state: 'ready' };
  }
  var STATE_TEXT = { check: ['проверка', 'checking'], transfer: ['передача файлов', 'sending files'], installing: ['установка', 'installing'],
    binding: ['приём результата', 'taking the result'], legs: ['проверка выходов', 'checking the exits'], ready: ['работает', 'running'],
    leg_down: ['выходы не отвечают', 'exits not answering'],
    failed: ['не поставилась', 'not installed'], purging: ['удаляется с ноды', 'being deleted from the node'] };
  var KIND = { goamnezia: 'awg', govless: 'vless' };
  // NODE-W5: название и теги — на языке страницы ([ru, en]); после PATCH — как ввели
  function tr2(x) { return Array.isArray(x) ? ML(x[0], x[1]) : x; }
  function nameOf(n) { return n.nm ? tr2(n.nm) : null; }
  function tagsOf(n) { return (n.tg || []).map(tr2); }
  function xaddr(e, n) { return / · /.test(e.name) ? e.name.split(' · ')[1] : n.addr4; }
  function row(n) {
    if (n.refused) {                       // отказ до установки (flow.add: state refused, ни задачи, ни кольца)
      return { id: n.id, host: n.host, name: null, tags: [], port: 22, state: 'refused', code: 'E_PKG_CHECKSUM',
        text: ML('отказ, на ноде ничего не менялось: Установочные файлы повреждены (goinstaller).', 'refused, nothing changed on the exit node: The installation files are damaged (goinstaller).'),
        products: [], exits: [], fp: n.fp, key_type: 'ed25519', iid: n.id.replace('n-', 'i-'), left: [], kept: [], step: null, progress: null, access: null,
        running: false, halted: false, addr4: n.addr4, addr6: null, group: null, created: n.t0, ring: null, installed_by_kaskad: true, managed: false,
        addrs: null, reach: null, reach_text: null, has_xui_access: false, xui_panel_port: null, docker_user_lock: false, docker_user_ports: [] };
    }
    var s = n.purging ? { step: null, state: 'purging' } : stepOf(n), r = ringOf(n), done = s.step === 'access' || s.step === 'done';
    var tx = STATE_TEXT[s.state] || ['', ''];
    var ex = n.purging ? [] : (done || r.stage >= 5 ? n.exits : []).map(function (e) {
      var a = xaddr(e, n);
      // как flow._exit_pub: name — внутреннее имя пользователя продукта на ноде (k-…-v4), where — имя строки пула (Н-112)
      var vl = /VLESS/.test(e.name), fam = /:/.test(a) ? 6 : 4;
      return { name: 'k-' + n.id.slice(2, 10) + '-' + (vl ? 'vless' : 'awg2') + '-v' + fam, where: e.name, id: e.id, family: fam, kind: vl ? 'vless' : 'awg', addr: a, profile: vl ? null : 'awg2' };
    });
    var hasXui = !n.taken && n.products.some(function (p) { return p.id === 'govless'; });
    var text = n.text ? tr2(n.text) : (ML(tx[0], tx[1]) + (n.fail ? ML(': файлы не дошли до ноды', ': the files did not reach the exit node') : ''));
    return { id: n.id, host: n.host, name: nameOf(n), tags: tagsOf(n), port: 22, state: s.state, code: n.fail ? 'E_TRANSFER' : (n.legDown ? 'E_LEG_DOWN' : (n.code || null)),
      detail: n.detail || null,
      text: text,
      products: n.products, exits: ex, fp: n.fp, key_type: 'ed25519', iid: n.id.replace('n-', 'i-'),
      left: [], kept: [], step: s.step, progress: s.progress || null, access: s.step === 'access' && !n.taken ? 'pending' : null,
      running: !!n.purging || (!n.fail && !n.legDown && !done), halted: !!n.fail || !!n.legDown, deleting: !!n.deleting, addr4: n.addr4, addr6: n.addr6 || null, group: 'main', created: n.t0, ring: n.purging ? null : r,
      installed_by_kaskad: !n.taken, managed: true, addrs: n.addrs || null,
      has_xui_access: hasXui, xui_panel_port: hasXui ? (n.xuiPort || 2096) : null,
      docker_user_lock: n.docker_user_lock === true, docker_user_ports: n.docker_user_lock ? [443] : [],
      reach: n.noReach ? 'E_SSH_AUTH' : null, reach_text: n.noReach ? ML('нода не пустила goKaskad K-3 по его ключу — добавьте ноду заново', 'the node refused goKaskad K-3’s key — add the node again') : null };
  }
  // выходы ноды — продукты × семейства, как flow.users_of (по выходу на продукт и семейство; IPv6 — когда у ноды он есть):
  // «Поставить 4 выхода» окна кончается четырьмя выходами, а выходы по IPv6 дают сцене nov6 предупреждение этапа 3
  function node(host, addr4, t0, extra) {
    var x = extra || {}, prods = x.products || [{ id: 'goamnezia', version: '1.0.14', mode: 'lite', domain: null }, { id: 'govless', version: '1.4.9', mode: 'lite', domain: null }];
    var fams = (x.fams || [4, 6]).filter(function (f) { return f === 4 || x.addr6; });
    var exits = [];
    prods.forEach(function (p) { fams.forEach(function (f) { exits.push({ id: 'e-' + hex(10), name: (p.id === 'govless' ? 'VLESS' : 'AmneziaWG') + ' · ' + (f === 6 ? x.addr6 : addr4) }); }); });
    return Object.assign({ id: nid(), host: host, addr4: addr4, t0: t0, fp: 'SHA256:' + hex(43), shown: false, products: prods, exits: exits }, x);
  }
  var NODES = [];
  if (scene === '1' || scene === 'fail' || scene === 'u' || scene === 'nov6' || scene === 'same') {
    NODES.push(node('192.0.2.10', '192.0.2.10', now() - 3600, { shown: true, addr6: '2001:db8::10', nm: ['Хельсинки · основная', 'Helsinki · main'], tg: ['FI', 'Aeza', ['стрим', 'stream']],
      down: ['e-a1b2c3d4e3'], exits: [{ id: 'e-a1b2c3d4e1', name: 'AmneziaWG · 192.0.2.10' }, { id: 'e-a1b2c3d4e2', name: 'VLESS · 192.0.2.10' }, { id: 'e-a1b2c3d4e3', name: 'AmneziaWG · 2001:db8::10' }],
      taken: scene === 'u', noReach: scene === 'u', unreach: scene === 'u',
      addrs: [{ family: 4, addr: '192.0.2.10' }, { family: 6, addr: '2001:db8::10' }].concat(scene === 'u' ? [{ family: 4, addr: '192.0.2.11' }, { family: 6, addr: '2001:db8::11' }] : []) }));
    NODES.push(node('exit.example.com', '192.0.2.20', now() - 9));
  }
  if (scene === 'fail') NODES.push(node('192.0.2.30', '192.0.2.30', now() - 600, { fail: true }));
  // NODE-HDR: метка хода в шапке — этап 3 без хода времени, длинное название (30 знаков: многоточие внутри метки)
  if (scene === 'hdr' || scene === 'hdr2') NODES.push(node('192.0.2.60', '192.0.2.60', now() - 10, { freeze: 10, nm: ['Франкфурт-на-Майне · резерв 02', 'Frankfurt am Main · backup 002'] }));
  if (scene === 'hdr2') NODES.push(node('192.0.2.61', '192.0.2.61', now() - 3600, { shown: true, deleting: true, nm: ['Стокгольм', 'Stockholm'] }));
  if (scene === 'hdrbad' || scene === 'hdrmix') {
    if (scene === 'hdrmix') NODES.push(node('192.0.2.60', '192.0.2.60', now() - 10, { freeze: 10, nm: ['Франкфурт-на-Майне · резерв 02', 'Frankfurt am Main · backup 002'] }));
    var bad = node('192.0.2.62', '192.0.2.62', now() - 600, { fail: true, nm: ['Варшава', 'Warsaw'] });
    NODES.push(bad);
    // её установку видели (память панели «w»: вкладку закрыли во время установки) — поломку метка отметит при загрузке
    try { g.localStorage.setItem('kaskad-node-help', JSON.stringify({ w: [[bad.id, 'inst']], h: [], a: [] })); } catch (e) { /* приватное окно */ }
  }
  if (scene === 'v4dom') {
    NODES.push(node('192.0.2.70', '192.0.2.70', now() - 3600, { shown: true, addr6: null, fams: [4],
      nm: ['Амстердам · IPv4', 'Amsterdam · IPv4'], tg: ['NL', 'IPv4'], docker_user_lock: false,
      products: [{ id: 'goamnezia', version: '1.0.14', mode: 'lite', domain: null }, { id: 'govless', version: '1.5.0', mode: 'pro', domain: 'v4.example.com' }] }));
  }
  function partialNode() {
    return node('192.0.2.80', '192.0.2.80', now() - 3600, { shown: true, addr6: '2001:db8::80',
      nm: ['Франкфурт · IPv6', 'Frankfurt · IPv6'], tg: ['DE', 'IPv6'],
      docker_user_lock: true, code: 'E_LEGS_SOME', detail: { down: 2, total: 4 },
      text: ['работают 2 из 4', '2 of 4 working'],
      products: [{ id: 'goamnezia', version: '1.0.14', mode: 'lite', domain: null }, { id: 'govless', version: '1.5.0', mode: 'pro', domain: 'de.example.com' }],
      exits: [
        { id: 'e-p41a2b3c41', name: 'AmneziaWG · 192.0.2.80' },
        { id: 'e-p61a2b3c42', name: 'AmneziaWG · 2001:db8::80' },
        { id: 'e-p42a2b3c43', name: 'VLESS · 192.0.2.80' },
        { id: 'e-p62a2b3c44', name: 'VLESS · 2001:db8::80' }
      ],
      down: ['e-p41a2b3c41', 'e-p42a2b3c43'] });
  }
  if (scene === 'partial') {
    NODES.push(partialNode());
  }
  if (scene === 'legdown') {
    var ld = partialNode();
    ld.legDown = true;
    ld.code = 'E_LEG_DOWN';
    ld.detail = null;
    ld.text = ['выходы не отвечают: ни один выход ноды не ответил', 'exits not answering: none of the exit node exits answered'];
    ld.down = ld.exits.map(function (e) { return e.id; });
    NODES.push(ld);
  }
  if (scene === '12') {
    [['192.0.2.10', ['Хельсинки · основная', 'Helsinki · main'], ['FI', 'Aeza', ['стрим', 'stream']]], ['exit.example.com', null, []],
      ['192.0.2.21', ['Стокгольм', 'Stockholm'], ['SE', 'Aeza']], ['192.0.2.22', ['Варшава', 'Warsaw'], ['PL', 'AdminVPS']],
      ['192.0.2.23', ['Амстердам', 'Amsterdam'], ['NL', 'Cloud VPS', ['игры', 'games']]], ['192.0.2.24', null, ['DE']],
      ['192.0.2.25', ['Франкфурт · резерв', 'Frankfurt · backup'], ['DE', ['резерв', 'backup']]], ['192.0.2.26', ['Рига', 'Riga'], ['LV']],
      ['192.0.2.27', ['Вена', 'Vienna'], ['AT', 'Aeza']], ['192.0.2.28', ['Таллин', 'Tallinn'], ['EE', ['тест', 'test']]],
      ['192.0.2.29', ['Цюрих', 'Zurich'], ['CH', ['стрим', 'stream']]], ['192.0.2.31', ['Хельсинки · запасная', 'Helsinki · spare'], ['FI', ['резерв', 'backup']]]
    ].forEach(function (x, i) {
      var a = /^\d/.test(x[0]) ? x[0] : '192.0.2.20', n = node(x[0], a, now() - 3600 - i, { shown: true, nm: x[1], tg: x[2] });
      if (i === 11) n.down = [n.exits[1].id];                          // одна нода — с выходом «не отвечает»
      NODES.push(n);
    });
  }

  var S = null;                                         // сессия добавления (одна, как web.start)
  function tick() {
    if (!S || FINAL.indexOf(S.step) >= 0) return;
    var e = now() - S.t;
    if (S.step === 'starting' && e > 0.8) set({ step: 'fp', phase: 'fp', waiting: true, fp: 'SHA256:' + hex(43), key_type: 'ed25519' }, ML('Ключ сервера получен', 'Got the server key'));
    else if (S.step === 'probe' && e > 1.5) {
      // NODE-RETAKE (?nodes=retake): нода подключена к другому Kaskad — вопрос «Забрать её?» до «Что ставим»
      if (scene === 'retake' && !S.retaken) set({ step: 'retake', phase: 'login', waiting: true }, ML('Нода выхода подключена к другому goKaskad K-3', 'The exit node is connected to another goKaskad K-3'));
      else if (scene === 'refuse') set({ step: 'refused', phase: 'what', waiting: false, code: 'E_PROBE_RAM', text: ML('На ноде меньше 1 ГБ памяти — рекомендуем от 2 ГБ', 'The exit node has less than 1 GB of memory — 2 GB or more is recommended') });
      else set({ step: 'what', phase: 'what', waiting: true, facts: { os: 'Debian 12', arch: 'x86_64', mem_mb: 1980, disk_free_mb: 18400, v4: [S.host.indexOf('example') >= 0 ? '192.0.2.40' : S.host],
        v6: scene === 'v4dom' ? [] : ['2001:db8::40'], products: { goinstaller: scene === 'take' ? '1.3.2' : null, goamnezia: scene === 'take' ? '1.0.14' : null, govless: null }, ufw: { active: scene === 'ufw', limit22: scene === 'ufw' },
        kaskad_v6: !(scene === 'nov6' || M.nodesNoV6) } }, ML('Нода проверена', 'Exit node checked'));
    } else if (S.step === 'check' && e > 2) set({ step: 'setup', phase: 'setup', waiting: false }, ML('Настраиваю вход goKaskad K-3 на ноде', 'Setting up goKaskad K-3’s access on the exit node'));
    else if (S.step === 'setup' && e > 1.5) {
      var n = node(S.host, S.facts.v4[0], S.taken ? now() - 30 : now(), { products: S.products, taken: !!S.taken, fams: S.fams, addr6: S.addr6, docker_user_lock: S.docker_user_lock === true });
      if (scene === 'partial') {
        var v4Down = n.exits.filter(function (x) { return !/:/.test(x.name); }).map(function (x) { return x.id; });
        if (v4Down.length && v4Down.length < n.exits.length) {
          n.down = v4Down;
          n.code = 'E_LEGS_SOME';
          n.detail = { down: v4Down.length, total: n.exits.length };
        }
      }
      NODES.push(n);
      set({ step: 'started', phase: 'setup', waiting: false, node: n.id, iid: n.id.replace('n-', 'i-') }, ML('Установка запущена', 'The installation started'));
    }
  }
  function set(o, line) {
    Object.assign(S, o, { t: now(), updated: S.updated + 1 });
    if (line) S.lines = S.lines.concat([line]).slice(-12);
  }
  function pub() {
    if (!S) return null;                  // сцена сбросила окно (nodesDemo), а ответ ещё в пути
    var o = { step: S.step, phase: S.phase, waiting: !!S.waiting, host: S.host, port: S.port, auth: S.auth, lines: S.lines.slice(), updated: S.updated };
    ['fp', 'key_type', 'facts', 'line', 'node', 'iid', 'code', 'text', 'record'].forEach(function (k) { if (S[k] != null) o[k] = S[k]; });
    if (S.phase === 'setup' || S.step === 'started') o.ring = { stage: 1, stage_part: S.step === 'started' ? 1 : 0, error: false, fact: ML('Настраиваю вход goKaskad K-3 на ноде', 'Setting up goKaskad K-3’s access on the exit node'), since: Math.round(S.t0 || S.t) };
    if (S.waiting && FINAL.indexOf(S.step) < 0) o.idle_left = Math.max(0, Math.round(1800 - (now() - S.t)));
    return o;
  }
  function mine(b) { return S && b && typeof b.sid === 'string' && b.sid === S.sid; }
  var NOT_SID = function () { return fail(403, ML('Это окно добавления уже закрыто', 'This add window is already closed'), 'sid'); };
  var NOT_NOW = function () { return fail(409, ML('Сейчас этот ответ не нужен', 'This answer is not needed now'), 'not_now', { step: S ? S.step : null }); };

  function add(b) {
    tick();
    if (scene === 'busy' || (S && FINAL.indexOf(S.step) < 0)) {
      return fail(409, ML('Ноду уже добавляют в другом окне', 'An exit node is already being added in another window'), 'busy', { busy: true, step: S ? S.step : 'fp', host: S ? S.host : '192.0.2.50' });
    }
    var host = String((b && b.host) || '').trim().toLowerCase();
    if (!host) return fail(400, ML('Укажите адрес ноды', 'Enter the address of the exit node'), 'bad');
    S = { sid: hex(64), host: host, port: Number(b.port) || 22, auth: b.auth === 'key' ? 'key' : 'password', step: 'starting', phase: 'fp', waiting: false, lines: [], updated: 1, t: now() };
    // scene same — as flow._same_host (stand r23 §5e): the address is already a node here — refused by that record,
    // before any key or password; the window offers «Удалить ноду» of the record (record). A node that refused or failed
    // is not one: the server drops its record and adds the address anew («Проверить снова», Н-99). Other scenes keep
    // adding a known address (the checks of the window type 192.0.2.10)
    var rec = scene === 'same' ? NODES.filter(function (n) { return n.host === host && !n.refused && !n.fail; })[0] : null;
    if (rec) set({ step: 'refused', code: 'E_PRODUCT_PRESENT', record: rec.id,
      // the words of the panel's window (flow.text rec="panel": the node by its name, else its address; the button below)
      text: ML('goKaskad K-3 уже знает этот адрес — это нода выхода «' + (nameOf(rec) || rec.host) + '»; по его записи на ней goAmnezia pro 1.0.14. Если сервер переустановили — нажмите «Удалить ноду» и добавьте его снова; иначе выберите другой сервер.',
        'goKaskad K-3 already knows this address — it is the exit node “' + (nameOf(rec) || rec.host) + '”; its record says goAmnezia pro 1.0.14 is there. If the server was reinstalled, press “Delete exit node” and add it again; otherwise pick another server.') }, null);
    return json(200, { ok: true, sid: S.sid, state: pub() });
  }
  function answer(b) {
    if (!mine(b)) return NOT_SID();
    tick();
    if (b.step !== S.step || !S.waiting) return NOT_NOW();
    if (b.step === 'fp' || b.step === 'key') {
      if (Number(b.value) !== 1) { set({ step: 'cancelled', waiting: false }, ML('Отменено', 'Canceled')); return json(200, { ok: true, state: pub() }); }
      if (b.step === 'fp' && S.auth === 'key') {
        set({ step: 'key', phase: 'login', waiting: true, line: 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI' + hex(40) + ' kaskad-exit-node' }, ML('Ключ goKaskad K-3 для ноды готов', 'goKaskad K-3’s key for the exit node is ready'));
      } else if (b.step === 'fp') {
        set({ step: 'password', phase: 'login', waiting: true }, null);
      } else {
        set({ step: 'probe', phase: 'login', waiting: false, line: null }, ML('Вхожу по ключу…', 'Signing in with the key…'));
      }
      return json(200, { ok: true, state: pub() });
    }
    if (b.step === 'retake') {
      if (Number(b.value) !== 1) { set({ step: 'cancelled', waiting: false }, ML('Отменено', 'Canceled')); return json(200, { ok: true, state: pub() }); }
      S.retaken = true;
      set({ step: 'probe', phase: 'login', waiting: false }, ML('Забираю ноду выхода…', 'Taking the exit node…'));
      return json(200, { ok: true, state: pub() });
    }
    if (b.step === 'what') {
      var v = b.value || {}, pr = Array.isArray(v.products) ? v.products.filter(function (x) { return x === 'goamnezia' || x === 'govless'; }) : [];
      // семейства — как окно (nExits): выбранные, иначе по фактам ноды; адрес IPv6 «без него» (none) — без выходов по IPv6
      var v6 = S.facts.v6 || [];
      S.fams = (Array.isArray(v.families) && v.families.length ? v.families : v6.length ? [4, 6] : [4]).filter(function (f) { return f === 4 || (f === 6 && v.addr6 !== 'none' && v6.length); });
      S.addr6 = S.fams.indexOf(6) >= 0 ? (v.addr6 && v.addr6 !== 'none' ? v.addr6 : v6[0]) : null;
      if (v.take === true) {                           // U2: взять выходы с установленного — без условий и установки
        S.products = ['goamnezia', 'govless'].filter(function (id) { return S.facts.products[id]; }).map(function (id) { return { id: id, version: S.facts.products[id], mode: 'lite', domain: null }; });
        S.taken = true; S.t0 = now();
        set({ step: 'check', phase: 'check', waiting: false }, ML('Беру выходы с установленного продукта', 'Taking the exits of the installed product'));
        return json(200, { ok: true, state: pub() });
      }
      if (!pr.length) return fail(400, ML('Выберите хотя бы один продукт', 'Choose at least one product'), 'bad');
      if (v.accept_terms !== true) return fail(400, ML('Нужно согласие с условиями', 'The terms need to be accepted'), 'bad');
      if (v.gv_mode === 'pro' && !v.domain) return fail(400, ML('Для TLS своим доменом нужен домен', 'TLS with your domain needs a domain'), 'bad');
      S.products = pr.map(function (id) { return { id: id, version: id === 'goamnezia' ? '1.0.14' : '1.4.9', mode: id === 'goamnezia' ? (v.ga_mode || 'lite') : (v.gv_mode || 'lite'), domain: id === 'govless' ? v.domain || null : null }; });
      S.docker_user_lock = v.docker_user_lock === true;
      S.t0 = now();
    set({ step: 'check', phase: 'check', waiting: false }, ML('Проверяю, что поставится', 'Checking what will be installed'));
      return json(200, { ok: true, state: pub() });
    }
    return NOT_NOW();
  }
  function password(text) {
    var s = String(text || ''), i = s.indexOf('\n'), sid = i > 0 ? s.slice(0, i) : '';
    if (!mine({ sid: sid })) return NOT_SID();
    tick();
    if (S.step !== 'password' || !S.waiting) return fail(409, ML('Сначала подтвердите отпечаток ключа', 'Confirm the key fingerprint first'), 'password_first', { step: S.step });
    if (s.slice(i + 1) === 'wrong') set({ step: 'refused', waiting: false, code: 'E_SSH_AUTH', text: ML('Пароль не подошёл — на ноде ничего не менялось', 'The password did not work — nothing changed on the exit node') }, null);
    else set({ step: 'probe', waiting: false }, ML('Вхожу по паролю…', 'Signing in with the password…'));
    return json(200, { ok: true, state: pub() });
  }
  function cancel(b) {
    if (b && b.other === true) { if (S && FINAL.indexOf(S.step) < 0) set({ step: 'cancelled', waiting: false }, null); return json(200, { ok: true, state: null }); }
    if (!mine(b)) return NOT_SID();
    if (FINAL.indexOf(S.step) < 0) set({ step: 'cancelled', waiting: false }, ML('Отменено, на ноде ничего не осталось', 'Canceled, nothing left on the exit node'));
    return later(400, function () { return json(200, { ok: true, state: pub() }); });
  }
  // выходы нод в пуле (GET gw/exits): с этапа 5 — строки с источником {kind: node}; down — «не отвечает»
  function withNodeExits(p) {
    return p.then(function (r) {
      return r.json().then(function (doc) {
        var tpl = doc && Array.isArray(doc.exits) && doc.exits[0];
        if (!tpl) return json(r.status, doc);
        var k = 0;
        NODES.forEach(function (n) {
          var g = ringOf(n);
          if (n.fail || n.purging || g.stage < 5) return;                 // «Удалить всё с ноды»: выходы уже ушли из пула
          n.exits.forEach(function (e) {
            var up = (n.down || []).indexOf(e.id) < 0, vl = /VLESS/.test(e.name);
            doc.exits.push(Object.assign({}, tpl, { id: e.id, index: 900 + (k++), name: e.name, name_short: e.name, named: true, where: n.addr4, host: n.addr4, addr: /:/.test(e.name) ? e.name.split(' · ')[1] : n.addr4, ip: /:/.test(e.name) ? 'v6' : 'v4', country: '', city: '', label: '', kind: vl ? 'vless' : 'awg',
              version: vl ? '' : '2.0', source: { kind: 'node', id: n.id }, node: { id: n.id, name: nameOf(n) || n.host, managed: true, host: n.host, tags: tagsOf(n) }, enabled: true, problem: null, detail: null,
              state: up ? 'alive' : 'dead', alive: up, usable: up, health: up ? 'ok' : 'off' }));
          });
        });
        return json(r.status, doc);
      });
    });
  }
  // мастер (шаг exits): выходы готовых нод — строками шага {id, name, kind, title, where, usable, state, text, source};
  // первый выход этапа «Через выходы» переводит маршрут в пул, как ключ (steps.s_exits → _route_after_add)
  function withWizardExits(p) {
    return p.then(function (r) {
      return r.json().then(function (doc) {
        var d = doc && doc.data;
        if (!d || !Array.isArray(d.exits)) return json(r.status, doc);
        NODES.forEach(function (n) {
          if (n.fail || n.purging || ringOf(n).stage < 5) return;
          n.exits.forEach(function (e) {
            if (d.exits.some(function (x) { return x.id === e.id; })) return;
            var up = (n.down || []).indexOf(e.id) < 0, vl = /VLESS/.test(e.name);
            d.exits.push({ id: e.id, name: e.name, kind: vl ? 'xray' : 'awg', proto: vl ? 'vless' : null, title: vl ? 'VLESS' : 'AmneziaWG 2.0', where: n.addr4 + (vl ? ':443' : ':51820'),
              enabled: true, usable: up, handshake: null, state: up ? 'ok' : 'err', source: { kind: 'node', id: n.id },
              text: up ? ML('работает', 'works') : ML('не работает: нет ответа', 'not working: no answer') });
          });
        });
        d.total = d.exits.length; d.alive = d.exits.filter(function (x) { return x.usable; }).length;
        var W = g.KASKAD_SETUP_MOCK && g.KASKAD_SETUP_MOCK.state;
        if (W && W.answers && W.answers.route_pool_on_add && d.exits.length) { W.answers.route_pool_on_add = false; if (W.route) { W.route.via = 'pool'; d.route = W.route; } }
        return json(r.status, doc);
      });
    });
  }
  M.nodesDemo = function (what) {
    S = null;
    NODES = [];
    M.nodesNoV6 = what === 'nov6';        // у сервера goKaskad K-3 нет IPv6, а у готовой ноды есть выход по IPv6
    if (what === 'nov6') NODES.push(node('192.0.2.10', '192.0.2.10', now() - 3600, { shown: true, addr6: '2001:db8::10',
      exits: [{ id: 'e-a1b2c3d4e1', name: 'AmneziaWG · 192.0.2.10' }, { id: 'e-a1b2c3d4e3', name: 'AmneziaWG · 2001:db8::10' }] }));
    if (what === 'run') NODES.push(node('192.0.2.10', '192.0.2.10', now() - 3));
    if (what === 'done') NODES.push(node('192.0.2.10', '192.0.2.10', now() - 3600, { shown: true }));
    if (what === 'fail') NODES.push(node('192.0.2.30', '192.0.2.30', now() - 600, { fail: true }));
    if (what === 'refused') NODES.push(node('192.0.2.40', '192.0.2.40', now() - 30, { refused: true, products: [], exits: [] }));
    if (what === 'partial') NODES.push(partialNode());
  };
  function find(id) { for (var i = 0; i < NODES.length; i++) if (NODES[i].id === id) return i; return -1; }
  // часть U: адреса и продукты ноды (caps), выдать выход, удалить выход
  function addrsOf(n) { return n.addrs || [{ family: 4, addr: n.addr4 }].concat(n.addr6 ? [{ family: 6, addr: n.addr6 }] : []); }
  // Н-92: у goAmnezia pro — профили 3.1 и 2.0 (как ставит её установщик); выход «уже есть» — по продукту и профилю
  var PROFS = ['awg3', 'awg2'];
  function has(n, id, a, pf) { return n.exits.some(function (e) { return xaddr(e, n) === a && (/VLESS/.test(e.name) ? 'govless' : 'goamnezia') === id && (!pf || (e.profile || 'awg2') === pf); }); }
  function caps(id) {
    var k = find(id);
    if (k < 0) return GONE();
    var n = NODES[k];
    return later(700, function () {
      return json(200, { ok: true, addrs: addrsOf(n).map(function (a) {
        var hv = {};
        n.products.forEach(function (p) { hv[p.id] = has(n, p.id, a.addr, p.id === 'goamnezia' ? PROFS[0] : null); });
        PROFS.forEach(function (x) { hv['goamnezia:' + x] = has(n, 'goamnezia', a.addr, x); });
        return { family: a.family, addr: a.addr, have: hv };
      }), products: n.products.map(function (p) { return p.id === 'goamnezia' ? { id: p.id, version: p.version, can: true, profiles: PROFS } : { id: p.id, version: p.version, can: true }; }) });
    });
  }
  function nodeExit(method, id, eid, b, u) {
    var k = find(id);
    if (k < 0) return GONE();
    var n = NODES[k];
    if (method === 'POST') {
      var a = String(b.addr || ''), pr = b.product, pf = pr === 'goamnezia' ? (b.profile || PROFS[0]) : null;
      if (!KIND[pr] || !addrsOf(n).some(function (x) { return x.addr === a; })) return fail(409, ML('Это не адрес ноды', 'Not an address of the node'), 'E_ADDR_NOT_NODE');
      if (has(n, pr, a, pf)) return fail(409, ML('На этом адресе выход продукта уже есть', 'The product has an exit on this address already'), 'E_EXIT_PRESENT');
      if (pr === 'goamnezia' && /:/.test(a) && a !== n.addr6) {
        return later(900, function () { return fail(409, ML('На этой ноде выход по второму IPv6 недоступен — выберите основной адрес.', 'An exit on the second IPv6 is not available on this node — choose the main address.'), 'E_UNSUPPORTED', { detail: { product: pr, what: 'feature:addr6' } }); });
      }
      var e = { id: 'e-' + hex(10), name: (pr === 'govless' ? 'VLESS · ' : (pf === 'awg3' ? 'AmneziaWG 3.1 · ' : 'AmneziaWG · ')) + a, profile: pf };
      n.exits.push(e);
      return later(1200, function () { return json(200, { ok: true, exit: { name: e.name, id: e.id, family: /:/.test(a) ? 6 : 4, kind: KIND[pr], addr: a, profile: pf }, existed: false, legs: true, node: row(n) }); });
    }
    var x = n.exits.filter(function (e) { return e.id === eid; })[0];
    if (!x) return fail(404, ML('У ноды нет такого выхода', 'The node has no such exit'), 'gone', { gone: true });
    if (n.unreach && u.searchParams.get('local') !== '1') return later(900, function () { return fail(409, ML('Нода не ответила по SSH — проверьте, что сервер включён', 'The node did not answer over SSH — check that the server is on'), 'E_SSH_CONNECT', { detail: {} }); });
    n.exits = n.exits.filter(function (e) { return e !== x; });
    return later(700, function () { return json(200, { ok: true, exit: x.name, id: x.id, on_node: u.searchParams.get('local') === '1' ? 'kept' : 'removed' }); });
  }
  // NODE-W5 + [q41]: PATCH {name?, tags?, docker_user_lock?} — правила сервера коротко (store.clean_name / clean_tags)
  function label(n, b) {
    var bad = function (ru, en) { return fail(400, ML(ru, en), 2); }, keys = Object.keys(b);       // код USAGE сервера — число
    if (!keys.length || keys.some(function (k) { return k !== 'name' && k !== 'tags' && k !== 'docker_user_lock'; })) return bad('Неизвестное поле', 'Unknown field');
    if ('docker_user_lock' in b && typeof b.docker_user_lock !== 'boolean') return bad('Поле docker_user_lock должно быть логическим', 'docker_user_lock must be a boolean');
    if ('name' in b) {
      var v = b.name == null ? '' : String(b.name).trim().replace(/\s+/g, ' ');
      if (Array.from(v).length > 40) return bad('Название ноды: не длиннее 40 знаков (сейчас ' + Array.from(v).length + ').', 'Exit node name: 40 characters at most (now ' + Array.from(v).length + ').');
      if (/[\x00-\x1f\x7f|]/.test(v)) return bad('Название ноды: управляющие знаки и «|» нельзя.', 'Exit node name: control characters and “|” are not allowed.');
    }
    var tags = null;
    if ('tags' in b) {
      if (b.tags !== null && !Array.isArray(b.tags)) return bad('Теги — список', 'Tags are a list');
      tags = [];
      for (var i = 0; i < (b.tags || []).length; i++) {
        var x = String(b.tags[i]).trim();
        if (!x) continue;
        if (Array.from(x).length > 20) return bad('Тег ноды «' + x + '»: не длиннее 20 знаков.', 'Exit node tag “' + x + '”: 20 characters at most.');
        if (/,/.test(x)) return bad('Тег ноды «' + x + '»: без запятой — запятая разделяет теги.', 'Exit node tag “' + x + '”: no comma — a comma separates the tags.');
        if (!tags.some(function (y) { return y.toLowerCase() === x.toLowerCase(); })) tags.push(x);
      }
      if (tags.length > 5) return bad('Тегов у ноды — не больше 5 (указано ' + tags.length + ').', 'An exit node has 5 tags at most (' + tags.length + ' given).');
    }
    if ('name' in b) n.nm = v && v !== n.host ? v : null;
    if (tags) n.tg = tags;
    if ('docker_user_lock' in b) n.docker_user_lock = b.docker_user_lock;
    return later(300, function () { return json(200, { ok: true, node: row(n) }); });
  }
  var GONE = function () { return fail(404, ML('Такой ноды выхода нет', 'No such exit node'), 'gone', { gone: true }); };

  M.fetch = function (url, init) {
    var u = new URL(String(url), location.href), path = u.pathname.replace(/^.*?\/api\//, '/api/'), method = ((init && init.method) || 'GET').toUpperCase();
    if (method === 'POST' && path === '/api/setup/step/exits' && NODES.length) return withWizardExits(base(url, init));
    if (path === '/api/setup/ux/nodes' || path.indexOf('/api/setup/ux/nodes/') === 0) path = '/api/gw/nodes' + path.slice('/api/setup/ux/nodes'.length);
    if (method === 'GET' && path === '/api/gw/exits' && NODES.length) return withNodeExits(base(url, init));
    // сухой прогон удаления выхода ноды (пул мока его не знает): маршрутов на нём нет
    var dm = /^\/api\/gw\/exits\/(e-[0-9a-f]{10})$/.exec(path);
    if (dm && method === 'DELETE' && NODES.some(function (n) { return n.exits.some(function (e) { return e.id === dm[1]; }); })) return json(200, { ok: true, id: dm[1], rev: null, moves: [], warnings: [] });
    if (path !== '/api/gw/nodes' && path.indexOf('/api/gw/nodes/') !== 0) return base(url, init);
    var raw = init && typeof init.body === 'string' ? init.body : '', b = {};
    if (path !== '/api/gw/nodes/add/password') { try { b = raw ? JSON.parse(raw) : {}; } catch (e) { b = {}; } }
    if (method === 'GET' && path === '/api/gw/nodes') {
      tick();
      NODES = NODES.filter(function (n) { return !(n.purging && now() - n.purging > 12); });  // «Удалить всё с ноды» кончилось
      // kaskad_v6 — как panel.nodes.nodes_list: false, когда у нод есть выходы по IPv6, а у сервера Kaskad IPv6 нет
      var rows = NODES.map(row), six = rows.some(function (n) { return n.exits.some(function (e) { return e.family === 6; }); });
      return json(200, { ok: true, nodes: rows, add: S && FINAL.indexOf(S.step) < 0 ? { active: true, step: S.step, host: S.host } : (scene === 'busy' ? { active: true, step: 'fp', host: '192.0.2.50' } : null),
        kaskad_v6: six ? !(scene === 'nov6' || M.nodesNoV6) : null });
    }
    var cm = /^\/api\/gw\/nodes\/(n-[0-9a-f]{8})\/caps$/.exec(path);
    if (method === 'GET' && cm) return caps(cm[1]);
    var xm = /^\/api\/gw\/nodes\/(n-[0-9a-f]{8})\/exits(?:\/([A-Za-z0-9_-]+))?$/.exec(path);
    if (xm && (method === 'POST' || method === 'DELETE')) return nodeExit(method, xm[1], xm[2], b, u);
    var lm = /^\/api\/gw\/nodes\/(n-[0-9a-f]{8})$/.exec(path);
    if (lm && method === 'PATCH') { var li = find(lm[1]); return li < 0 ? GONE() : label(NODES[li], b); }
    if (method !== 'POST' && method !== 'DELETE') return base(url, init);
    if (path === '/api/gw/nodes/add') return add(b);
    if (path === '/api/gw/nodes/add/state') {
      if (!mine(b)) return NOT_SID();
      tick();
      if (typeof b.since === 'number' && b.since === S.updated && FINAL.indexOf(S.step) < 0) return later(700, function () { tick(); return json(200, { ok: true, state: pub() }); });
      return json(200, { ok: true, state: pub() });
    }
    if (path === '/api/gw/nodes/add/answer') return answer(b);
    if (path === '/api/gw/nodes/add/password') return password(raw);
    if (path === '/api/gw/nodes/add/cancel') return cancel(b);
    var m = /^\/api\/gw\/nodes\/(n-[0-9a-f]{8})(\/retry|\/access|\/ip-check)?$/.exec(path);
    if (!m) return base(url, init);
    var k = find(m[1]);
    if (k < 0) return GONE();
    var n = NODES[k];
    if (method === 'POST' && m[2] === '/ip-check') {
      if (!b || b.consent !== true) return json(400, { ok: false, code: 'bad' });
      return json(200, { ok: true, result: { verdict: 'ok', total: 30, ok: 29, pct: 97, cached: false, ts: now() },
        live: { alive: 1, total: 1, bad: 0 } });
    }
    if (method === 'DELETE' && !m[2]) {
      var keep = u.searchParams.get('keep_exits') === '1', purge = u.searchParams.get('mode') === 'purge';
      if (purge && n.taken) return fail(409, ML('Продукт на этой ноде ставил не goKaskad K-3 — «Удалить всё с ноды» недоступно', 'goKaskad K-3 did not install the product on this node — «Delete everything» is not available'), 'E_USAGE');
      if (purge) { n.purging = now(); return later(600, function () { return json(200, { ok: true, node: n.id, exits_removed: n.exits.map(function (e) { return e.id; }), manual: null, purging: true, row: row(n) }); }); }
      NODES.splice(k, 1);
      return later(600, function () { return json(200, { ok: true, node: n.id, exits_removed: keep ? [] : n.exits.map(function (e) { return e.id; }), manual: null, purging: false }); });
    }
    if (method !== 'POST') return base(url, init);
    if (m[2] === '/retry') { if (n.fail) { n.fail = false; n.t0 = now(); } return later(500, function () { return json(200, { ok: true, node: row(n) }); }); }
    if (m[2] === '/access') {
      var gv = n.products.filter(function (p) { return p.id === 'govless'; })[0];
      var xp = '/panel-' + hex(6) + '/';
      var xui = (!n.taken && gv) ? (n.xui || (n.xui = { url: 'https://' + (gv.domain || n.addr4) + ':' + (n.xuiPort || 2096) + xp,
        username: 'admin', password: ML('пароль-пример-', 'example-password-') + hex(6), panel_port: n.xuiPort || 2096, web_base_path: xp })) : null;
      if (b && b.kind === 'xui') {
        return json(200, { ok: true, shown: !!xui, has_xui: !!xui, xui: xui,
          lines: xui ? ['3X-UI: ' + xui.url + '  ' + xui.username + ' / ' + xui.password] : [], lost: false });
      }
      if (stepOf(n).step !== 'access') {
        if (xui) return json(200, { ok: true, shown: true, has_xui: true, xui: xui, lines: ['3X-UI: ' + xui.url + '  ' + xui.username + ' / ' + xui.password], lost: false });
        return json(200, { ok: true, shown: false, has_xui: false, xui: null, lines: [], lost: false });
      }
      n.shown = true;
      return json(200, { ok: true, shown: true, has_xui: !!xui, xui: xui, lines: n.products.map(function (p) {
        if (p.id === 'govless' && xui) return '3X-UI: ' + xui.url + '  ' + xui.username + ' / ' + xui.password;
        return (p.id === 'goamnezia' ? 'goAmnezia pro' : 'goVLESS') + ': https://' + n.addr4 + ':' + (p.id === 'goamnezia' ? '8443' : '2096') + '/panel-' + hex(8) + '  admin / ' + ML('пароль-пример-', 'example-password-') + hex(6);
      }) });
    }
    return base(url, init);
  };
})(typeof window !== 'undefined' ? window : globalThis);
