/* Kaskad K-3 demo — the strip on top of every page: «Демо: данные выдуманы, подключиться нельзя», the pages of the
   demo, RU/EN and the theme. Narrow screens: the pages and switches behind «Меню». No inline styles (CSP style-src
   'self'): classes of demo.css. Needs pre.js (window.KaskadDemo). */
(function () {
  "use strict";
  var D = window.KaskadDemo;
  if (!D || document.querySelector(".kd-bar")) return;
  var t = D.t;
  var here = location.href.split(/[?#]/)[0];
  var page = here.indexOf(D.setup) === 0 ? "setup" : here.indexOf(D.install) === 0 ? "install"
    : here.indexOf(D.panel) === 0 ? "panel" : "home";
  var demoPage = page === "home" || page === "install";

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") e.textContent = attrs[k];
      else if (k === "on") Object.keys(attrs.on).forEach(function (ev) { e.addEventListener(ev, attrs.on[ev]); });
      else if (attrs[k] !== null && attrs[k] !== undefined) e.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) e.append(c); });
    return e;
  }
  var SUN = "M12 4V2m0 20v-2m8-8h2M2 12h2m13.66-5.66 1.41-1.41M4.93 19.07l1.41-1.41m0-11.32L4.93 4.93m14.14 14.14-1.41-1.41M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z";
  var MOON = "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z";
  function svg(d) {
    var NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", "16"); s.setAttribute("height", "16"); s.setAttribute("aria-hidden", "true");
    p.setAttribute("d", d); p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor"); p.setAttribute("stroke-width", "2");
    p.setAttribute("stroke-linecap", "round"); p.setAttribute("stroke-linejoin", "round");
    s.append(p);
    return s;
  }

  var links = [
    ["home", D.home, t("Главная", "Home")],
    ["install", D.install, t("Установка", "Install")],
    ["setup", D.setup, t("Мастер", "Wizard")],
    ["panel", D.panel, t("Панель", "Panel")]
  ];
  var nav = el("nav", { class: "kd-bar__nav", "aria-label": t("Страницы демо", "Demo pages") }, links.map(function (l) {
    return el("a", { class: "kd-bar__link", href: D.link(l[1]), "aria-current": l[0] === page ? "page" : null, text: l[2] });
  }));
  var langs = el("div", { class: "kd-bar__seg", role: "group", "aria-label": t("Язык", "Language") }, ["ru", "en"].map(function (l) {
    return el("button", { type: "button", class: "kd-bar__segb", lang: l, "aria-pressed": D.lang === l ? "true" : "false",
      text: l === "ru" ? "RU" : "EN", on: { click: function () { if (l !== D.lang) D.setLang(l); } } });
  }));
  var th = D.theme();
  var themeBtn = el("button", { type: "button", class: "kd-bar__icon",
    "aria-label": th === "dark" ? t("Светлая тема", "Light theme") : t("Тёмная тема", "Dark theme"),
    title: th === "dark" ? t("Светлая тема", "Light theme") : t("Тёмная тема", "Dark theme"),
    on: { click: function () {
      var next = D.theme() === "dark" ? "light" : "dark";
      D.setTheme(next);
      if (demoPage && window.KaskadDemoTheme) { window.KaskadDemoTheme(next); paintTheme(); }
      else location.reload();
    } } }, [svg(th === "dark" ? SUN : MOON)]);
  function paintTheme() {
    var now = D.theme(), lbl = now === "dark" ? t("Светлая тема", "Light theme") : t("Тёмная тема", "Dark theme");
    themeBtn.replaceChildren(svg(now === "dark" ? SUN : MOON));
    themeBtn.setAttribute("aria-label", lbl);
    themeBtn.setAttribute("title", lbl);
  }
  var tools = el("div", { class: "kd-bar__tools", id: "kd-bar-tools" }, [nav, langs, themeBtn]);
  var menuBtn = el("button", { type: "button", class: "kd-bar__menu", "aria-expanded": "false", "aria-controls": "kd-bar-tools",
    text: t("Меню", "Menu") });
  var bar = el("div", { class: "kd-bar", role: "region", "aria-label": t("Демо", "Demo") }, [
    el("span", { class: "kd-bar__badge", text: t("Демо", "Demo") }),
    el("span", { class: "kd-bar__note" }, [
      el("span", { class: "kd-bar__long", text: t("Данные выдуманы, подключиться нельзя", "Made-up data, you can't connect") }),
      el("span", { class: "kd-bar__short", text: t("Данные выдуманы", "Made-up data") })
    ]),
    menuBtn, tools
  ]);
  function setOpen(on) {
    bar.classList.toggle("is-open", on);
    menuBtn.setAttribute("aria-expanded", on ? "true" : "false");
  }
  menuBtn.addEventListener("click", function () { setOpen(!bar.classList.contains("is-open")); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && bar.classList.contains("is-open")) { setOpen(false); menuBtn.focus(); } });
  document.addEventListener("click", function (e) { if (bar.classList.contains("is-open") && !bar.contains(e.target)) setOpen(false); });
  document.body.prepend(bar);
  document.documentElement.setAttribute("data-demo-bar", "");

  // the title of the tab says «demo» (the panel and the wizard set their own titles)
  var tail = " · " + t("демо", "demo");
  function title() { if (document.title && !/демо|demo/i.test(document.title)) document.title += tail; }
  title();
  var tEl = document.querySelector("title");
  if (tEl && window.MutationObserver) new MutationObserver(title).observe(tEl, { childList: true, characterData: true, subtree: true });
}());
