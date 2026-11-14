/* Kaskad — окно видео-подсказки (vid.js): плеер «картинка в картинке» внутри страницы. Чистый JS без библиотек.

   Переносимый блок: ядро — это окно (window.KaskadVid), обвязка — страница, которая его открывает (мастер: setup.js,
   videoPlaques / vidOpen). Окно ничего не знает о мастере: ролик, тексты и «что не закрывать» ему передают.

       KaskadVid.open(clip, { texts, opener, avoid, onChange })   clip — { id, title, poster, sources: [{ src, type }] }
       KaskadVid.close({ quiet })   KaskadVid.current() -> id | ""   KaskadVid.sync({ inert })   KaskadVid.state()
       (quiet — страница закрывает окно сама, посреди своей отрисовки: без onChange и без возврата фокуса)

   Как открыть, решает openGeo (владелец 14.11): телефон и планшет (палец — pointer: coarse) и узкое окно браузера
   (< FULL_BELOW) — ролик сразу во весь экран: окно на всю страницу (data-dock="full"), на телефоне и планшете ещё и
   полный экран браузера (Fullscreen API, где он есть для элемента). Страница под ним не нажимается и не прокручивается
   (inert, data-qsv="full" на <html>); закрывают ×, Esc, выход из полного экрана и «Назад» браузера (жест телефона):
   окно кладёт в историю свою запись и снимает её, когда закрывается.
   Компьютер — плавающее окно справа внизу, над нижней панелью страницы (avoid), такой ширины, чтобы текст на кадре
   читался (openGeo). Тянется за шапку в любое место экрана, меняет размер за правый нижний угол (16:9),
   сворачивается в полоску и закрывается (× или Esc). С клавиатуры: «рука» в шапке и угол двигаются стрелками
   (Shift — крупнее). Место и ширину, которые выбрал человек, браузер помнит для каждого размера экрана отдельно
   (localStorage, ключ KEY: «ширина×высота экрана» → три числа, ничего секретного).

   Ролик — <video> с несколькими <source>: HEVC первым, H.264 запасным — браузер берёт первый, который умеет играть.
   Адреса — того же сервера (CSP панели: default-src 'self'). Не загрузился — строка в самом окне и «Повторить»;
   страница работает дальше.

   CSP style-src 'self': инлайновых стилей нет — место и размер окна задают переменные CSS (style.setProperty). */
(function (g) {
  "use strict";

  const KEY = "kaskad.vid.win", SCREENS = 8, SCREEN = /^\d{1,5}x\d{1,5}$/;
  const HEAD = 44, FOOT = 14, EDGE = 8, MIN_W = 280, MAX_W = 1600, STEP = 16;
  // открыть: во весь экран — палец или окно уже FULL_BELOW; иначе ширина OPEN_MIN…OPEN_MAX, с шапкой — не выше OPEN_TALL экрана
  const FULL_BELOW = 1100, OPEN_MIN = 560, OPEN_MAX = 1100, OPEN_TALL = 0.6;
  const COARSE = "(pointer: coarse)";
  const W = { el: null, video: null, body: null, msg: null, minBtn: null, playBtn: null, title: null,
    clip: null, geo: null, min: false, full: false, coarse: false, o: {}, pos: {}, mem: {}, drag: null, skip: 0, more: 0, seek: null,
    inerted: [], hist: false, fs: false };

  // ── Место и размер: чистые функции (tests/setup/test_setup_media_js.py) ─────────────────────────────────────────
  // ширины, при которых окно целиком помещается в экран vw × vh
  function widths(vw, vh) {
    const max = Math.max(160, Math.min(MAX_W, vw - 2 * EDGE, Math.floor((vh - 2 * EDGE - HEAD - FOOT) * 16 / 9)));
    return { min: Math.min(MIN_W, max), max: max };
  }
  function heightOf(w, min) { return HEAD + (min ? 0 : Math.round(w * 9 / 16) + FOOT); }
  // окно целиком в экране: ширина в пределах, до края не ближе EDGE; не число (испорченная запись) — как ноль
  function fitGeo(geo, vw, vh, min) {
    const lim = widths(vw, vh), n = (v) => (typeof v === "number" && isFinite(v) ? v : 0);
    const w = Math.round(Math.max(lim.min, Math.min(lim.max, n(geo && geo.w) || OPEN_MIN)));
    const x = Math.round(Math.max(EDGE, Math.min(vw - w - EDGE, n(geo && geo.x))));
    const y = Math.round(Math.max(EDGE, Math.min(vh - heightOf(w, min) - EDGE, n(geo && geo.y))));
    return { x: x, y: y, w: w };
  }
  // доля ширины экрана у окна при открытии: половина до 1440 px, 40 % на 1920, треть от 2560; между — плавно
  function share(vw) {
    if (vw <= 1440) return 0.5;
    if (vw <= 1920) return 0.5 - 0.1 * (vw - 1440) / 480;
    if (vw <= 2560) return 0.4 - (0.4 - 1 / 3) * (vw - 1920) / 640;
    return 1 / 3;
  }
  // Как открыть ролик в экране vw × vh. coarse — палец (телефон, планшет); footTop — верх нижней панели страницы
  // (панели нет — низ экрана). -> { mode: "full" | "float", x, y, w, h }: full — во весь экран; float — окно справа
  // внизу над нижней панелью: ширина по доле экрана (share) в пределах OPEN_MIN…OPEN_MAX, высота с шапкой — не больше
  // OPEN_TALL экрана; низкий экран или высокая панель — окно меньше, но целиком в экране (fitGeo)
  function openGeo(vw, vh, coarse, footTop) {
    if (coarse || vw < FULL_BELOW) return { mode: "full", x: 0, y: 0, w: vw, h: vh };
    const floor = footTop > 0 && footTop < vh ? footTop : vh;
    const want = Math.min(OPEN_MAX, Math.max(OPEN_MIN, Math.round(vw * share(vw))));
    const tall = Math.floor((vh * OPEN_TALL - HEAD - FOOT) * 16 / 9);
    const room = Math.floor((floor - 16 - EDGE - HEAD - FOOT) * 16 / 9);
    const w = fitGeo({ x: 0, y: 0, w: Math.max(1, Math.min(want, tall, room)) }, vw, vh, false).w;
    const geo = fitGeo({ x: vw - w - 24, y: floor - heightOf(w, false) - 16, w: w }, vw, vh, false);
    return { mode: "float", x: geo.x, y: geo.y, w: geo.w, h: heightOf(geo.w, false) };
  }
  // новый размер за правый нижний угол: левый верхний угол стоит, окно не выходит за экран
  function sizeGeo(geo, w, vw, vh) {
    const lim = widths(vw, vh);
    const room = Math.min(lim.max, vw - EDGE - geo.x, Math.floor((vh - EDGE - geo.y - HEAD - FOOT) * 16 / 9));
    return fitGeo({ x: geo.x, y: geo.y, w: Math.max(lim.min, Math.min(room, w)) }, vw, vh, false);
  }

  // ── Что помнит браузер: только место и ширина окна — для каждого размера экрана своё ───────────────────────────
  // запись: { "1920x1080": { x, y, w }, … }, не больше SCREENS экранов (последние). Чужая или испорченная запись (и
  // прежняя, 3.3.7.21: одно { x, y, w } без экрана) не берётся — окно открывается по openGeo.
  const num = (v) => typeof v === "number" && isFinite(v);
  function screenKey() {
    const s = g.screen || {}, w = Math.round(s.width), h = Math.round(s.height);
    return w > 0 && h > 0 ? w + "x" + h : "0x0";
  }
  function places() {
    const out = {};
    let d = null;
    try { d = JSON.parse(g.localStorage.getItem(KEY) || "null"); } catch (e) { d = null; }
    if (d && typeof d === "object" && !Array.isArray(d)) {
      for (const k of Object.keys(d)) {
        const e = d[k];
        if (SCREEN.test(k) && e && [e.x, e.y, e.w].every(num)) out[k] = { x: e.x, y: e.y, w: e.w };
      }
    }
    return out;
  }
  function saved() {
    const k = screenKey(), p = places();                          // хранилище закрыто — что помнит эта страница
    return Object.prototype.hasOwnProperty.call(p, k) ? p[k] : W.mem[k] || null;
  }
  function keep() {
    const k = screenKey(), geo = { x: W.geo.x, y: W.geo.y, w: W.geo.w };
    W.mem[k] = geo;                                                // хранилище закрыто — место живёт до перезагрузки
    try {
      const p = places();
      delete p[k];
      p[k] = geo;                                                  // последним: старые экраны уходят первыми
      const all = Object.keys(p);
      for (const s of all.slice(0, Math.max(0, all.length - SCREENS))) delete p[s];
      g.localStorage.setItem(KEY, JSON.stringify(p));
    } catch (e) { /* хранилище закрыто или полно */ }
  }

  // ── DOM без innerHTML ───────────────────────────────────────────────────────────────────────────────────────────
  function el(tag, a, kids) {
    const n = document.createElement(tag);
    for (const k of Object.keys(a || {})) {
      const v = a[k];
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of kids || []) if (c) n.append(c);
    return n;
  }
  function icon(name, px, cls) {
    const svg = g.KaskadIcons && g.KaskadIcons.svg(name, px || 16);
    return el("span", { class: "gi" + (cls ? " " + cls : ""), "aria-hidden": "true" }, [svg]);
  }
  const tx = (k) => (W.o.texts && W.o.texts[k]) || "";
  const view = () => ({ vw: document.documentElement.clientWidth || g.innerWidth, vh: g.innerHeight });
  function coarse() { try { return g.matchMedia(COARSE).matches; } catch (e) { return false; } }
  // верх того, что окно не должно закрывать (нижняя панель страницы); её нет на экране — низ экрана
  function footTop() {
    const f = W.o.avoid ? document.querySelector(W.o.avoid) : null;
    const r = f && f.getClientRects().length ? f.getBoundingClientRect() : null;
    return r && r.height > 0 ? r.top : g.innerHeight;
  }

  // ── Окно ────────────────────────────────────────────────────────────────────────────────────────────────────────
  function build() {
    W.title = el("b", { class: "qs-vid__title" });
    const grip = el("button", { type: "button", class: "qs-vid__grip", "data-k": "vid-move" }, [icon("grip", 16)]);
    W.playBtn = el("button", { type: "button", class: "qs-vid__btn qs-vid__play", "data-act": "play", "data-k": "vid-play" },
      [icon("play", 14, "qs-vid__i-play"), icon("pause", 14, "qs-vid__i-pause")]);
    W.minBtn = el("button", { type: "button", class: "qs-vid__btn qs-vid__min", "data-act": "min", "data-k": "vid-min", "aria-expanded": "true" },
      [icon("chevron-down", 16)]);
    const close = el("button", { type: "button", class: "qs-vid__btn", "data-act": "close", "data-k": "vid-close" }, [icon("xmark", 16)]);
    const head = el("div", { class: "qs-vid__head" }, [grip, W.title, W.playBtn, W.minBtn, close]);
    W.video = el("video", { class: "qs-vid__v", controls: true, playsinline: true, preload: "metadata", "data-k": "vid-video" });
    W.msg = el("div", { class: "qs-vid__msg", role: "status", "aria-live": "polite" });
    W.body = el("div", { class: "qs-vid__body", "data-state": "load" }, [W.video, W.msg]);
    const size = el("button", { type: "button", class: "qs-vid__size", "data-k": "vid-size" });
    const foot = el("div", { class: "qs-vid__foot" }, [size]);
    W.el = el("section", { class: "qs-vid", role: "dialog", "aria-modal": W.full ? "true" : "false", tabindex: "-1", "data-k": "vid-win",
      "data-dock": W.full ? "full" : "float" }, [head, W.body, foot]);
    W.grip = grip; W.size = size; W.close = close;

    head.addEventListener("pointerdown", (e) => grab(e, head, "move"));
    size.addEventListener("pointerdown", (e) => grab(e, size, "size"));
    for (const n of [head, size]) {
      n.addEventListener("pointermove", dragMove);
      n.addEventListener("pointerup", dragEnd);
      n.addEventListener("pointercancel", dragEnd);
    }
    grip.addEventListener("keydown", gripKey);
    size.addEventListener("keydown", sizeKey);
    W.playBtn.addEventListener("click", () => { if (W.video.paused) play(); else W.video.pause(); });
    W.minBtn.addEventListener("click", () => setMin(!W.min));
    close.addEventListener("click", () => closeWin());
    W.video.addEventListener("play", playing);
    W.video.addEventListener("pause", playing);
    // ролик готов к показу — строка «загружаем» уходит (и когда браузер не начал играть сам: есть кнопки ролика)
    for (const ev of ["loadedmetadata", "loadeddata", "playing"]) W.video.addEventListener(ev, () => state("ok"));
    // браузер обещал играть источник (HEVC), а декодер отказал посреди ролика — следующий (H.264) с того же места
    W.video.addEventListener("error", () => { if (W.more > 0) { remember(); load(true, W.skip + 1); } else state("fail"); });
  }
  function words() {
    W.el.setAttribute("aria-label", tx("win") || W.clip.title || "");
    W.title.textContent = W.clip.title || "";
    for (const pair of [[W.grip, "move"], [W.size, "size"], [W.close, "close"]]) {
      pair[0].setAttribute("aria-label", tx(pair[1]));
      pair[0].setAttribute("title", tx(pair[1]));
    }
    minWords();
    playing();
  }
  function minWords() {
    const s = tx(W.min ? "max" : "min");
    W.minBtn.setAttribute("aria-label", s);
    W.minBtn.setAttribute("title", s);
    W.minBtn.setAttribute("aria-expanded", W.min ? "false" : "true");
  }
  function playing() {
    if (!W.el) return;
    const on = !W.video.paused && !W.video.ended;
    W.el.toggleAttribute("data-playing", on);
    W.playBtn.setAttribute("aria-label", tx(on ? "pause" : "play"));
    W.playBtn.setAttribute("title", tx(on ? "pause" : "play"));
  }
  // состояние ролика: load — грузится (строка поверх кадра), ok — играет, fail — не загрузился (строка и «Повторить»)
  function state(s) {
    if (!W.el || W.body.getAttribute("data-state") === s) return;
    W.body.setAttribute("data-state", s);
    W.msg.replaceChildren();
    if (s === "load") W.msg.append(el("span", { text: tx("loading") }));
    if (s === "fail") {
      const again = el("button", { type: "button", class: "ga-btn ga-btn--tertiary ga-btn--sm", "data-k": "vid-retry" }, [el("span", { text: tx("retry") })]);
      again.addEventListener("click", () => load(true));
      W.msg.append(el("span", { text: tx("fail") }), again);
    }
  }
  function play() {
    try { const p = W.video.play(); if (p && p.catch) p.catch(() => {}); } catch (e) { /* без жеста браузер не начнёт сам */ }
  }
  function remember() {
    if (!W.clip || !W.video || W.video.readyState < 1) return;      // ролик ещё не узнал длину: место прежнее (или переход)
    const at = W.video.currentTime || 0, d = W.video.duration;
    W.pos[W.clip.id] = at > 1 && !(isFinite(d) && at > d - 1) ? at : 0;      // досмотренный начнётся сначала
  }
  // переход к прежнему месту ждёт метаданных именно этой загрузки: следующая (другой ролик, другой источник) его снимает
  function unseek() {
    if (W.seek && W.video) W.video.removeEventListener("loadedmetadata", W.seek);
    W.seek = null;
  }
  function unload() {
    unseek();
    try { W.video.pause(); } catch (e) { /* ещё не начинал */ }
    W.video.replaceChildren();
    W.video.removeAttribute("poster");
    try { W.video.load(); } catch (e) { /* без источника грузить нечего: браузер бросает загрузку */ }
  }
  // skip — сколько первых источников уже подвели в этом показе
  function load(start, skip) {
    const v = W.video, c = W.clip;
    unseek();
    v.replaceChildren();
    if (c.poster) v.setAttribute("poster", c.poster); else v.removeAttribute("poster");
    W.body.removeAttribute("data-state");
    // HEVC стоит первым: браузер без него (Firefox, Chrome без аппаратного декодера) возьмёт следующий — H.264
    const list = (c.sources || []).filter((s) => { try { return !s.type || v.canPlayType(s.type) !== ""; } catch (e) { return true; } }).slice(skip || 0);
    W.skip = skip || 0;
    W.more = list.length - 1;
    if (!list.length) { state("fail"); return; }
    state("load");
    list.forEach((s, i) => {
      const n = el("source", { src: s.src, type: s.type || null });
      if (i === list.length - 1) n.addEventListener("error", () => state("fail"));     // и последний не подошёл
      v.append(n);
    });
    v.load();
    const at = W.pos[c.id];
    if (at) {
      const seek = W.seek = () => { if (W.seek === seek) W.seek = null; if (W.clip === c) { try { v.currentTime = at; } catch (e) { /* с начала */ } } };
      v.addEventListener("loadedmetadata", seek, { once: true });
    }
    if (start) play();
  }

  // ── Место: плавающее окно или весь экран ────────────────────────────────────────────────────────────────────────
  function apply() {
    W.el.style.setProperty("--qsv-x", W.geo.x + "px");
    W.el.style.setProperty("--qsv-y", W.geo.y + "px");
    W.el.style.setProperty("--qsv-w", W.geo.w + "px");
  }
  function setGeo(geo) {
    const v = view();
    W.geo = fitGeo(geo, v.vw, v.vh, W.min);
    apply();
  }
  // плавающее окно: прежнее место (это окно, потом выбранное человеком для этого экрана) или openGeo; экран
  // изменился — окно снова целиком в нём. Весь экран держит CSS.
  function layout() {
    if (!W.el || W.full) return;
    const v = view();
    setGeo(W.geo || saved() || openGeo(v.vw, v.vh, false, footTop()));
  }
  // после перерисовки страницы: под окном страницы плеер не нажимается. Ролик во весь экран — сам над всеми окнами
  // страницы (они под ним inert), закрыть его можно всегда.
  function sync(o) {
    if (!W.el || W.full) return;
    if (o && o.inert !== undefined) W.el.inert = !!o.inert;
  }
  function setMin(on) {
    W.min = !!on;
    W.el.toggleAttribute("data-min", W.min);
    minWords();
    if (!W.full && W.geo) setGeo(W.geo);
  }
  // ── Весь экран: страница под окном, полный экран браузера, «Назад» ──────────────────────────────────────────────
  const fsEl = () => document.fullscreenElement || document.webkitFullscreenElement || null;
  function fullOn() {
    document.documentElement.setAttribute("data-qsv", "full");    // страница не прокручивается (vid.css, qs.css)
    W.inerted = [];
    for (const n of document.body.children) if (n !== W.el && !n.inert) { n.inert = true; W.inerted.push(n); }
    try { g.history.pushState({ qsv: 1 }, ""); W.hist = true; } catch (e) { W.hist = false; }
    g.addEventListener("popstate", onBack);
    document.addEventListener("fullscreenchange", onFs);
    document.addEventListener("webkitfullscreenchange", onFs);
    // полный экран браузера — телефону и планшету (нажатие ещё идёт: браузер разрешит); нет его у элемента (iPhone)
    // или отказал — окно и так на всю страницу
    const ask = W.coarse && (W.el.requestFullscreen || W.el.webkitRequestFullscreen);
    if (ask) { try { const p = ask.call(W.el); if (p && p.catch) p.catch(() => {}); } catch (e) { /* не дал */ } }
  }
  function fullOff() {
    g.removeEventListener("popstate", onBack);
    document.removeEventListener("fullscreenchange", onFs);
    document.removeEventListener("webkitfullscreenchange", onFs);
    W.fs = false;
    if (fsEl()) {
      const quit = document.exitFullscreen || document.webkitExitFullscreen;
      try { const p = quit && quit.call(document); if (p && p.catch) p.catch(() => {}); } catch (e) { /* браузер вышел сам */ }
    }
    for (const n of W.inerted) n.inert = false;
    W.inerted = [];
    document.documentElement.removeAttribute("data-qsv");
    // своя запись истории ещё сверху (закрыли × или Esc) — снять, чтобы «Назад» не стоял на месте
    if (W.hist) {
      W.hist = false;
      try { if (g.history.state && g.history.state.qsv) g.history.back(); } catch (e) { /* запись осталась — не страшно */ }
    }
  }
  function onBack() {
    if (!W.hist) return;
    W.hist = false;                                                // запись уже снята самим «Назад»
    closeWin();
  }
  // считается только полный экран самого окна (его просит fullOn на телефоне и планшете): кнопка полного экрана у
  // <video> (узкое окно компьютера) — свой полный экран ролика, выход из него окно не закрывает (ревью 3.3.7.22 F1)
  function onFs() {
    const f = fsEl();
    if (f && W.el && f === W.el) W.fs = true;
    else if (!f && W.fs) closeWin();                               // вышли из полного экрана (Esc, «Назад») — ролик закрыт
  }

  // ── Перетаскивание и размер: указатель и клавиатура ─────────────────────────────────────────────────────────────
  function grab(e, node, kind) {
    if (W.full || W.drag || e.button > 0 || (kind === "size" && W.min)) return;
    if (kind === "move" && e.target.closest && e.target.closest("[data-act]")) return;     // кнопки шапки — кнопки
    W.drag = kind === "move" ? { id: e.pointerId, kind: kind, dx: e.clientX - W.geo.x, dy: e.clientY - W.geo.y }
      : { id: e.pointerId, kind: kind, x0: e.clientX, y0: e.clientY, w0: W.geo.w };
    try { node.setPointerCapture(e.pointerId); } catch (x) { /* указатель уже отпущен */ }
    W.el.setAttribute("data-drag", kind);
    e.preventDefault();
  }
  function dragMove(e) {
    const d = W.drag;
    if (!d || e.pointerId !== d.id) return;
    if (d.kind === "move") { setGeo({ x: e.clientX - d.dx, y: e.clientY - d.dy, w: W.geo.w }); return; }
    const dx = e.clientX - d.x0, dy = (e.clientY - d.y0) * 16 / 9, v = view();
    W.geo = sizeGeo(W.geo, d.w0 + (Math.abs(dx) >= Math.abs(dy) ? dx : dy), v.vw, v.vh);
    apply();
  }
  function dragEnd(e) {
    const d = W.drag;
    if (!d || (e && e.pointerId !== d.id)) return;
    W.drag = null;
    W.el.removeAttribute("data-drag");
    keep();
  }
  function gripKey(e) {
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!d || W.full) return;
    e.preventDefault();
    const n = STEP * (e.shiftKey ? 4 : 1);
    setGeo({ x: W.geo.x + d[0] * n, y: W.geo.y + d[1] * n, w: W.geo.w });
    keep();
  }
  function sizeKey(e) {
    const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
    if (!d || W.full || W.min) return;
    e.preventDefault();
    const v = view();
    W.geo = sizeGeo(W.geo, W.geo.w + d * 2 * STEP * (e.shiftKey ? 4 : 1), v.vw, v.vh);
    apply();
    keep();
  }

  // ── Открыть, закрыть ────────────────────────────────────────────────────────────────────────────────────────────
  // Esc закрывает окно ролика; окно страницы поверх (aria-modal) закрывается первым, Esc в поле ввода — дело поля.
  // Ролик во весь экран закрывается Esc всегда, и Esc дальше не идёт (окна страницы под ним — не их Esc)
  function onKey(e) {
    if (e.key !== "Escape" || !W.el) return;
    if (!W.full) {
      if (W.el.inert || document.querySelector('[aria-modal="true"]')) return;
      const a = document.activeElement, inside = !!a && W.el.contains(a);
      if (!inside && a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) return;
      if (fsEl()) return;                                          // Esc выходит из полного экрана — этого хватит
    }
    e.preventDefault();
    if (W.full) e.stopPropagation();
    closeWin();
  }
  function changed() { if (typeof W.o.onChange === "function") W.o.onChange(current()); }
  function current() { return W.el && W.clip ? W.clip.id : ""; }
  function state0() {
    return { open: !!W.el, id: current(), min: W.min, dock: W.full ? "full" : "float", fs: !!W.el && W.fs, hist: W.hist,
      geo: W.geo ? { x: W.geo.x, y: W.geo.y, w: W.geo.w } : null };
  }
  function open(clip, o) {
    if (!clip || !clip.id || !Array.isArray(clip.sources) || !clip.sources.length) return false;
    if (W.el) remember();
    W.o = o || {};
    W.clip = clip;
    if (!W.el) {                                                   // как открыть, решается раз — пока окно открыто
      const v = view();
      W.coarse = coarse();
      W.full = openGeo(v.vw, v.vh, W.coarse, footTop()).mode === "full";
      W.geo = null;
      build();
      document.body.append(W.el);
      g.addEventListener("resize", layout);
      g.addEventListener("keydown", onKey, true);                  // раньше Esc окон страницы
      if (W.full) fullOn();
    }
    W.min = false;
    W.el.removeAttribute("data-min");
    W.el.inert = false;
    words();
    layout();
    load(true);
    try { W.el.focus({ preventScroll: true }); } catch (e) { W.el.focus(); }
    changed();
    return true;
  }
  function closeWin(o) {
    if (!W.el) return;
    remember();
    unload();
    g.removeEventListener("resize", layout);
    g.removeEventListener("keydown", onKey, true);
    if (W.full) fullOff();
    W.el.remove();
    W.el = W.video = W.body = W.msg = null;
    W.drag = null;
    W.geo = null;                                                  // следующий раз: место этого экрана или openGeo
    W.full = false;
    const opener = W.o.opener;
    W.clip = null;
    if (o && o.quiet) return;                                      // quiet: страница сама перерисовывается — ни onChange, ни фокуса
    changed();
    if (opener) {                                                  // фокус — кнопке, которая открыла ролик
      const b = document.querySelector('[data-k="' + String(opener).replace(/["\\]/g, "") + '"]');
      if (b) { try { b.focus({ preventScroll: true }); } catch (e) { b.focus(); } }
    }
  }

  // страницу перезагрузили, пока ролик был во весь экран: его запись истории ({ qsv }) осталась сверху, а окна уже нет —
  // снять пометку, чтобы fullOff не принял чужую запись за свою (ревью 3.3.7.22 F2)
  try { if (g.history && g.history.state && g.history.state.qsv) g.history.replaceState(null, ""); } catch (e) { /* нет истории */ }
  g.KaskadVid = { open: open, close: closeWin, current: current, sync: sync, state: state0 };
})(window);
