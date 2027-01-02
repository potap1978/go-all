/* Kaskad K-3 demo — the first script of every page of the demo (before boot.js of the panel).

   1. Language: ?lang=ru|en (the strip of the demo and the panel's own switch put it there) → remembered in this
      browser; otherwise the remembered one; otherwise the browser's. It is set on <html lang> before boot.js reads it,
      so the panel and the wizard start in it as under a server.
   2. Theme: the key «Вида» of the panel (kaskad-appearance-v1, theme dark|light) — panel, wizard and these pages agree.
   3. Hooks of the fake backends (dev mocks of the panel): window.KASKAD_SETUP_MOCK gets the video clips of the wizard
      from demo/data.js (static files beside) and the address of the panel of the demo instead of a server's.
      The hook wraps «fetch» of the mock object at call time: a mock file that wraps it later (var base = M.fetch;
      M.fetch = …) is still under the hook.
   4. The panel opens with a scene of its mock (PANEL_FLAGS in the address): exit nodes and TrustTunnel; the protocol
      the mock stops on purpose runs (the dead exit stays: it shows failover).
   window.KaskadDemo — { lang, root, home, install, setup, panel, panelIntro, link(href), setLang(l), theme(),
   setTheme(t), t(ru, en) }. */
(function () {
  "use strict";
  var LK = "kaskad-demo-lang", LOOK = "kaskad-appearance-v1";
  var root = document.documentElement;
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function put(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* closed storage: this page only */ } }

  var q = "";
  try { q = new URLSearchParams(location.search).get("lang") || ""; } catch (e) { q = ""; }
  var lang = q === "ru" || q === "en" ? q : get(LK);
  if (q === "ru" || q === "en") put(LK, q);
  if (lang !== "ru" && lang !== "en") {
    var nl = "";
    try { nl = String((navigator.languages && navigator.languages[0]) || navigator.language || ""); } catch (e) { nl = ""; }
    lang = /^(ru|uk|be|kk)\b/i.test(nl) ? "ru" : "en";
  }
  root.setAttribute("lang", lang);

  // the root of the demo — this file is <root>/demo/pre.js
  var me = document.currentScript && document.currentScript.src;
  var base = me ? new URL("../", me).href : new URL("./", location.href).href;

  function readLook() {
    try { var x = JSON.parse(get(LOOK) || "null"); return x && typeof x === "object" && !Array.isArray(x) ? x : {}; }
    catch (e) { return {}; }
  }
  function theme() {
    var th = readLook().theme;
    if (th === "light" || th === "dark") return th;
    if (th === "system" && Number(readLook().v) >= 3) {
      try { return matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"; } catch (e) { return "dark"; }
    }
    return "dark";
  }
  function withLang(href, l) {
    var u = new URL(href, location.href);
    u.searchParams.set("lang", l);
    return u.pathname + u.search + u.hash;
  }

  // the scene of the panel's mock (dev-mock*.js read the flags from the address when they load): two exit nodes —
  // one ready, one installing — and TrustTunnel with devices on it; a flag already in the address wins
  var PANEL_FLAGS = { nodes: "1", tt: "1" };
  var here = location.href.split(/[?#]/)[0];
  if (here.indexOf(base + "app/") === 0 && here.indexOf(base + "app/setup/") !== 0) {
    try {
      var cu = new URL(location.href), add = false;
      Object.keys(PANEL_FLAGS).forEach(function (k) { if (!cu.searchParams.has(k)) { cu.searchParams.set(k, PANEL_FLAGS[k]); add = true; } });
      if (add) history.replaceState(history.state, "", cu.pathname + cu.search + cu.hash);
    } catch (e) { /* old browser: the mock's own scene */ }
  }

  var D = window.KaskadDemo = {
    lang: lang,
    root: base,
    home: base,
    install: base + "install/",
    setup: base + "app/setup/",
    panel: base + "app/",
    panelIntro: withLang(base + "app/?intro=1", lang),
    unavailable: function () {
      var retry = document.createElement("a"), bar = document.querySelector(".kd-bar");
      var main = document.createElement("main");
      main.className = "kd-wrap";
      main.setAttribute("role", "alert");
      retry.href = location.href;
      retry.textContent = D.t("Не удалось загрузить демо. Повторить", "Could not load the demo. Retry");
      main.append(retry);
      document.body.replaceChildren(main);
      if (bar) document.body.prepend(bar);
    },
    t: function (ru, en) { return lang === "en" ? en : ru; },
    link: function (href) { return withLang(href, lang); },
    setLang: function (l) {
      if (l !== "ru" && l !== "en") return;
      put(LK, l);
      location.assign(withLang(location.href, l));
    },
    theme: theme,
    setTheme: function (th) {
      if (th !== "light" && th !== "dark") return;
      var x = readLook();
      x.theme = th;
      x.v = 3;
      put(LOOK, JSON.stringify(x));
    }
  };

  // ── hooks of the fake backends ──
  function fake(status, body) {
    return Promise.resolve({ ok: status >= 200 && status < 300, status: status,
      headers: { get: function () { return "application/json"; } },
      json: function () { return Promise.resolve(JSON.parse(JSON.stringify(body))); } });
  }
  // a fetch of a mock object, wrapped at call time (see the head of the file)
  function hookFetch(obj, wrap) {
    var inner = obj.fetch;
    try {
      Object.defineProperty(obj, "fetch", { configurable: true, enumerable: true,
        get: function () { var f = inner; return function (url, init) { return wrap(url, init, f); }; },
        set: function (f) { inner = f; } });
    } catch (e) { /* frozen object: no hook */ }
  }
  function trap(name, wrap, onSet) {
    var cur;
    try {
      Object.defineProperty(window, name, { configurable: true, enumerable: true,
        get: function () { return cur; },
        set: function (v) {
          cur = v;
          if (v && typeof v === "object" && typeof v.fetch === "function") hookFetch(v, wrap);
          if (v && onSet) onSet(v);
        } });
    } catch (e) { /* no hook */ }
  }
  // answers of the server that carry the address of the panel → the panel of the demo
  function relink(x) {
    if (Array.isArray(x)) return x.map(relink);
    if (!x || typeof x !== "object") return x;
    var o = {};
    Object.keys(x).forEach(function (k) {
      o[k] = (k === "panel_url" || k === "proxy_url") && typeof x[k] === "string" && x[k] ? D.panel : relink(x[k]);
    });
    // The wizard mock keeps its own product version. A mock backup may legitimately show an older version.
    if (o.id === "kaskad" && o.version && window.KASKAD_DEMO_DATA) o.version = window.KASKAD_DEMO_DATA.ver;
    return o;
  }
  // the JSON of an answer through fn: a real Response (mocks of the panel) — a new Response with the same status and
  // headers; the plain answer objects of the wizard's mock — the same object with json() wrapped
  function rewrite(p, fn) {
    return Promise.resolve(p).then(function (r) {
      if (!r || typeof r.json !== "function") return r;
      if (typeof Response !== "undefined" && r instanceof Response) {
        if (r.status === 204 || r.status === 304 || !/json/.test(r.headers.get("content-type") || "")) return r;
        return r.clone().json().then(function (doc) {
          return new Response(JSON.stringify(fn(doc)), { status: r.status, statusText: r.statusText, headers: r.headers });
        }, function () { return r; });
      }
      var json = r.json.bind(r);
      return Object.assign({}, r, { ok: r.ok, status: r.status, headers: r.headers,
        json: function () { return json().then(fn); } });
    });
  }
  // the version of the mock («3.3.0-mock») → the version of the release the demo is built from
  function version(x) {
    if (typeof x === "string") return x === "3.3.0-mock" ? ((window.KASKAD_DEMO_DATA || {}).ver || x) : x;
    if (Array.isArray(x)) return x.map(version);
    if (!x || typeof x !== "object") return x;
    var o = {};
    Object.keys(x).forEach(function (k) { o[k] = version(x[k]); });
    return o;
  }
  // video clips of the wizard: GET api/setup/media?stage=<kind> — the list of a node (kaskad.panel.media.listing),
  // files beside (app/media/qs/…); «ready» — always: the files are here
  function media(u, init) {
    var data = window.KASKAD_DEMO_DATA || {}, stages = data.media || {};
    var h = (init && init.headers) || {}, l = h["X-Kaskad-Lang"] === "en" ? "en" : h["X-Kaskad-Lang"] === "ru" ? "ru" : lang;
    var M = window.KASKAD_SETUP_MOCK, mode = (M && M.state && M.state.mode) || "node";
    var stage = u.searchParams.get("stage") || "";
    var up = new URL("../", location.href).href;           // the wizard lives in app/setup/, the files in app/media/
    var clips = (stages[stage] || []).filter(function (c) { return c.lang === l && (!c.modes.length || c.modes.indexOf(mode) >= 0); })
      .map(function (c) {
        return { id: c.id, stage: c.stage, title: c.title, dur: c.dur, ready: true,
          poster: c.poster ? up + c.poster : null,
          sources: c.sources.map(function (s) { return { src: up + s.src, type: s.type }; }) };
      });
    return fake(200, { ok: true, clips: clips });
  }
  trap("KASKAD_SETUP_MOCK", function (url, init, f) {
    var u;
    try { u = new URL(url, location.href); } catch (e) { return f(url, init); }
    if (/\/api\/setup\/media$/.test(u.pathname)) return media(u, init);
    return rewrite(f(url, init), relink);
  });
  trap("KASKAD_MOCK", function (url, init, f) { return rewrite(f(url, init), version); }, function (M) {
    // the scene of the demo: the mock stops AmneziaWG 1.5 on purpose (to test how a failure shows) — in the demo it
    // works; the dead exit «Tokyo» stays: it shows failover by levels
    try {
      var db = M.db && M.db(), a = db && db.inbounds && db.inbounds.awg1;
      if (a && a.running === false) { a.running = true; delete a.why; }
    } catch (e) { /* another mock: as it is */ }
  });
}());
