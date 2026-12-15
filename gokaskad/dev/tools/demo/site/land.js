/* Kaskad K-3 demo — the landing page and the replay page: links keep the language, the links to the repository and
   the guide (tools/build_demo.py --repo-url/--guide-url) or «soon», the version, the theme switched in place. */
(function () {
  "use strict";
  var D = window.KaskadDemo, data = window.KASKAD_DEMO_DATA || {};
  if (!D) return;
  document.title = document.getElementById("kd-scr") ? D.t("Установка — goKaskad K‑3 — демо", "Install — goKaskad K‑3 — demo")
    : D.t("goKaskad K‑3 — демо", "goKaskad K‑3 — demo");
  document.querySelectorAll("a[data-go]").forEach(function (a) { a.setAttribute("href", D.link(a.getAttribute("href"))); });
  document.querySelectorAll("[data-ver]").forEach(function (e) { e.textContent = data.ver || "—"; });
  var links = data.links || {};
  document.querySelectorAll("[data-link]").forEach(function (e) {
    var href = links[e.getAttribute("data-link")];
    if (!href || !/^https:\/\//.test(href)) return;
    var a = document.createElement("a");
    a.className = "kd-btn kd-btn--ghost";
    a.href = href;
    a.rel = "noopener noreferrer";
    a.target = "_blank";
    a.append.apply(a, Array.prototype.map.call(e.childNodes, function (n) { return n.cloneNode(true); }));
    a.querySelectorAll("[data-l]").forEach(function (s) { s.textContent = s.textContent.replace(/\s+—\s+(скоро|soon)$/, ""); });
    e.replaceWith(a);
  });
  // the theme in place: the accent as boot.js counts it (KaskadLook), no reload
  window.KaskadDemoTheme = function (th) {
    var root = document.documentElement, L = window.KaskadLook, look = {};
    try { look = JSON.parse(localStorage.getItem("kaskad-appearance-v1") || "{}") || {}; } catch (e) { look = {}; }
    root.setAttribute("data-theme", th);
    if (L && L.accents && L.apply) {
      var AC = L.accents(th, parseInt(look.hue, 10) || 200);
      L.apply(root, AC[look.accent] || AC.auto, th);
    }
  };
}());
