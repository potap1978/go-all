/* Kaskad Wave 2 (2E) — Universal 1-Icon Non-Overlapping Split-Pane AI Dock across all 36 K-3 Screens.
   Strict CSP: zero inline styles, zero DOM .style mutations (pure CSSOM stylesheet rule), zero setInterval. */
"use strict";

(() => {
  const STORAGE_MODE_KEY = "kaskad.ai.dock";
  const STORAGE_W_KEY = "kaskad.ai.dockW";
  const STORAGE_H_KEY = "kaskad.ai.dockH";
  const STORAGE_FX_KEY = "kaskad.ai.floatX";
  const STORAGE_FY_KEY = "kaskad.ai.floatY";
  const STORAGE_FW_KEY = "kaskad.ai.floatW";
  const STORAGE_FH_KEY = "kaskad.ai.floatH";
  const PLACEMENTS = ["right", "left", "bottom", "float"];
  const PLACE_LABEL_KEY = {
    right: "aip.place.right",
    left: "aip.place.left",
    bottom: "aip.place.bottom",
    float: "aip.place.float",
  };
  const SVG_NS = "http://www.w3.org/2000/svg";

  const ROUTE_CHIPS = {
    overview: [
      ["aip.ch.ov1L", "aip.ch.ov1P"],
      ["aip.ch.ov2L", "aip.ch.ov2P"],
      ["aip.ch.ov3L", "aip.ch.ov3P"],
    ],
    forwards: [
      ["aip.ch.fw1L", "aip.ch.fw1P"],
      ["aip.ch.fw2L", "aip.ch.fw2P"],
      ["aip.ch.fw3L", "aip.ch.fw3P"],
    ],
    inbounds: [
      ["aip.ch.ib1L", "aip.ch.ib1P"],
      ["aip.ch.ib2L", "aip.ch.ib2P"],
      ["aip.ch.ib3L", "aip.ch.ib3P"],
    ],
    people: [
      ["aip.ch.pp1L", "aip.ch.pp1P"],
      ["aip.ch.pp2L", "aip.ch.pp2P"],
      ["aip.ch.pp3L", "aip.ch.pp3P"],
    ],
    exits: [
      ["aip.ch.ex1L", "aip.ch.ex1P"],
      ["aip.ch.ex2L", "aip.ch.ex2P"],
      ["aip.ch.ex3L", "aip.ch.ex3P"],
    ],
    rules: [
      ["aip.ch.rl1L", "aip.ch.rl1P"],
      ["aip.ch.rl2L", "aip.ch.rl2P"],
      ["aip.ch.rl3L", "aip.ch.rl3P"],
    ],
    scheme: [
      ["aip.ch.sc1L", "aip.ch.sc1P"],
      ["aip.ch.sc2L", "aip.ch.sc2P"],
      ["aip.ch.sc3L", "aip.ch.sc3P"],
    ],
    settings: [
      ["aip.ch.st1L", "aip.ch.st1P"],
      ["aip.ch.st2L", "aip.ch.st2P"],
      ["aip.ch.st3L", "aip.ch.st3P"],
    ],
  };

  const STATE = {
    open: false,
    scrollOnOpen: false,
    placement: "right",
    sheet: "full",
    floatCustomPos: false,
    busy: false,
    status: null,
    loadedOnce: false,
    session: 0,
    pendingVoiceFlag: false,
    savedDataNav: null,
    savedSideIcons: null,
    activeRouteKey: "overview",
    nodeReturn: "",
    suggested: [],
  };

  let DOM = null;
  let DOCK_CSS_RULE = null;

  function detectLang() {
    const K = window.KaskadPanel;
    if (K && K.lang) return String(K.lang).toLowerCase().indexOf("en") === 0 ? "en" : "ru";
    const htmlLang = (document.documentElement.getAttribute("lang") || "").toLowerCase();
    return htmlLang.indexOf("en") === 0 ? "en" : "ru";
  }

  function dict() {
    const ru = (window.KASKAD_I18N_ADD && window.KASKAD_I18N_ADD["ai-popup"]) || {};
    if (detectLang() === "en") {
      const en = (window.KASKAD_I18N_ADD_EN && window.KASKAD_I18N_ADD_EN["ai-popup"]) || {};
      return Object.assign({}, ru, en);
    }
    return ru;
  }

  function tr(key, vars) {
    const K = window.KaskadPanel;
    let raw = "";
    const d = dict();
    if (d && Object.prototype.hasOwnProperty.call(d, key)) {
      raw = d[key];
    } else if (K && typeof K.t === "function") {
      raw = K.t(key, vars);
    } else {
      raw = key;
    }
    if (vars && typeof raw === "string") {
      Object.keys(vars).forEach((k) => {
        raw = raw.split("{" + k + "}").join(String(vars[k]));
      });
    }
    return raw;
  }

  function panelBase() {
    const p = typeof location !== "undefined" && location.pathname ? String(location.pathname) : "/";
    return p.replace(/[^/]*$/, "") || "/";
  }

  function resolveApiUrl(path) {
    const K = window.KaskadPanel;
    const clean = String(path || "").replace(/^\//, "");
    if (K && typeof K.apiUrl === "function") return K.apiUrl("/" + clean);
    return panelBase() + clean;
  }

  function cleanExitLabel(rawVal) {
    if (rawVal === null || rawVal === undefined) return "";
    if (typeof rawVal === "object") {
      const candCc = rawVal.actual || rawVal.ACTUAL || rawVal.code || rawVal.CODE || rawVal.cc || rawVal.CC || rawVal.expected || rawVal.EXPECTED || "";
      const cc = /^[A-Za-z]{2}$/.test(String(candCc).trim()) ? String(candCc).trim().toUpperCase() : "";
      const nm = typeof rawVal.name === "string" ? rawVal.name.trim() : "";
      return ((cc ? cc + " " : "") + nm).trim();
    }
    let s = String(rawVal).trim();
    if (!s) return "";
    let extractedCc = "";
    if (s.indexOf("{") >= 0 && s.indexOf("}") >= 0) {
      const mCc = /['"](?:CODE|CC|ACTUAL|EXPECTED|COUNTRY|ISO)['"]\s*:\s*['"]([A-Za-z]{2})['"]/i.exec(s);
      if (mCc) extractedCc = mCc[1].toUpperCase();
      let prev = "";
      while (prev !== s && s.indexOf("{") >= 0 && s.indexOf("}") >= 0) {
        prev = s;
        s = s.replace(/\{[^{}]*\}/g, " ");
      }
    }
    s = s.replace(/\[object Object\]/g, " ").replace(/\s+/g, " ").replace(/^[·\-, ]+|[·\-, ]+$/g, "");
    if (extractedCc) {
      if (!s) return extractedCc;
      if (s.toUpperCase().indexOf(extractedCc + " ") !== 0 && s.toUpperCase() !== extractedCc) {
        return extractedCc + " " + s;
      }
    }
    return s;
  }

  function countryLabels(item) {
    return (item.countries || []).map(cc=>window.KaskadPanel?.countryText?.(cc) || cc);
  }
  function humanizeTraceLabel(item) {
    if (!item) return "";
    const rawLbl = String(item.label || "").trim();
    if (rawLbl && !/^[a-z0-9]+_[a-z0-9_]+$/.test(rawLbl)) {
      return rawLbl;
    }
    const rawTool = String(rawLbl || item.tool || item.name || "").trim();
    if (!rawTool) return "";
    const words = rawTool.replace(/[_-]+/g, " ").trim();
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  function getDockCssRule() {
    if (DOCK_CSS_RULE) return DOCK_CSS_RULE;
    const sheets = document.styleSheets || [];
    for (let i = 0; i < sheets.length; i += 1) {
      const sh = sheets[i];
      try {
        const href = String(sh.href || "");
        const rules = sh.cssRules;
        if (!rules) continue;
        if (href.indexOf("ai-popup.css") >= 0 && rules.length > 0 && rules[0].selectorText === ":root") {
          DOCK_CSS_RULE = rules[0];
          return DOCK_CSS_RULE;
        }
      } catch (_e) {
        /* cross-origin or locked sheet */
      }
    }
    for (let i = 0; i < sheets.length; i += 1) {
      const sh = sheets[i];
      try {
        if (typeof sh.insertRule === "function") {
          const idx = sh.insertRule(":root {}", sh.cssRules ? sh.cssRules.length : 0);
          DOCK_CSS_RULE = sh.cssRules[idx];
          return DOCK_CSS_RULE;
        }
      } catch (_e) {
        /* ignore */
      }
    }
    return null;
  }

  function setDockCssVar(prop, val) {
    const rule = getDockCssRule();
    if (rule && rule.style && typeof rule.style.setProperty === "function") {
      rule.style.setProperty(prop, val);
    }
  }

  function isAuthenticatedPanel() {
    const loginHost = document.getElementById("loginHost");
    if (loginHost && !loginHost.hidden) return false;
    const tabs = document.getElementById("tabs");
    if (tabs && !tabs.hidden) return true;
    const head = document.getElementById("head");
    if (head && !head.hidden && head.children && head.children.length > 0) return true;
    const side = document.getElementById("side");
    if (side && side.hidden && loginHost) return false;
    return true;
  }

  function mk(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach((k) => {
        const v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") node.className = String(v);
        else if (k === "text") node.textContent = String(v);
        else if (k === "hidden") node.hidden = Boolean(v);
        else if (k.indexOf("on") === 0 && typeof v === "function") node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? "" : String(v));
      });
    }
    if (Array.isArray(children)) {
      children.forEach((c) => {
        if (c) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
      });
    }
    return node;
  }

  function svgIcon(kind) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");

    const addPath = (d) => {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      svg.appendChild(p);
    };
    const addRect = (x, y, w, h, rx) => {
      const r = document.createElementNS(SVG_NS, "rect");
      r.setAttribute("x", String(x));
      r.setAttribute("y", String(y));
      r.setAttribute("width", String(w));
      r.setAttribute("height", String(h));
      r.setAttribute("rx", String(rx || 2));
      svg.appendChild(r);
    };

    if (kind === "sparkle") {
      addPath("M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z");
      addPath("M19 16l.9 2.1L22 19l-2.1.9L19 22l-.9-2.1L16 19l2.1-.9L19 16z");
    } else if (kind === "dock") {
      addRect(3, 4, 18, 16, 2);
      addPath("M15 4v16");
    } else if (kind === "gear") {
      addPath("M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z");
      addPath("M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.08a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z");
    } else if (kind === "close") {
      addPath("M18 6L6 18");
      addPath("M6 6l12 12");
    } else if (kind === "stop") {
      addRect(6, 6, 12, 12, 2);
    } else if (kind === "mic") {
      addRect(9, 2, 6, 11, 3);
      addPath("M5 10a7 7 0 0 0 14 0");
      addPath("M12 17v4");
      addPath("M8 21h8");
    } else if (kind === "shell") {
      addRect(2,4,20,16,3);
      addPath("m6 9 3 3-3 3m6 0h5");
    } else if (kind === "server") {
      addRect(3,3,18,7,1.5);
      addRect(3,14,18,7,1.5);
      addPath("M7 6.5h.1M7 17.5h.1");
    } else {
      const path = {
        send:"M4 12h16m-7-7 7 7-7 7", plus:"M5 12h14M12 5v14", down:"m6 9 6 6 6-6",
        chat:"M3 4h18v13H9l-6 4z", arrow:"m9 6 6 6-6 6", pulse:"M2 12h5l3-8 4 16 3-8h5",
        route:"M6 8a3 3 0 1 1 .01 0M18 22a3 3 0 1 1 .01 0M6 8v1q0 3 3 3h6q3 0 3-3V4m-3 3 3-3 3 3M6 14v6",
        shield:"M12 3 4 6v6q0 6 8 10 8-4 8-10V6ZM12 8v5m0 3v.1",
      }[kind];
      if (path) addPath(path);
    }
    return svg;
  }

  async function apiJson(method, path, bodyObj) {
    const K = window.KaskadPanel;
    const normPath = "/" + String(path || "").replace(/^\//, "");
    if (K && typeof K.req === "function") {
      try {
        const res = await K.req(method, normPath, bodyObj);
        return res || { ok: true };
      } catch (err) {
        const noReply = method === "POST" && ["/api/gw/ai/chat", "/api/gw/ai/confirm"].includes(normPath) &&
          err && (err.code === "timeout" || err.code === "net" || (!err.body && [502, 504].includes(err.status)));
        return {
          ok: false,
          error: noReply ? tr("aip.lostReply") : (err && err.message) || tr("aip.errNet"),
          unconfigured: Boolean(err && ((err.body && err.body.unconfigured) || (err.data && err.data.unconfigured))),
        };
      }
    }

    const headers = { Accept: "application/json" };
    if (method !== "GET") {
      headers["X-Kaskad-Admin"] = "1";
    }
    const opts = { method, headers, credentials: "same-origin" };
    if (bodyObj !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(bodyObj);
    }
    const resp = await fetch(resolveApiUrl(normPath), opts);
    let data = null;
    try {
      data = await resp.json();
    } catch (_e) {
      data = { ok: false, error: tr("aip.errNet") };
    }
    if (!resp.ok && data && !data.error) {
      data.error = "HTTP " + resp.status;
    }
    return data || { ok: false, error: tr("aip.errNet") };
  }

  function isMobileViewport() {
    if (typeof document !== "undefined" && document.documentElement && document.documentElement.getAttribute("data-device") === "phone") {
      return true;
    }
    return window.innerWidth <= 640;
  }

  function readSavedPrefs() {
    try {
      const m = localStorage.getItem(STORAGE_MODE_KEY);
      if (m && PLACEMENTS.indexOf(m) >= 0) STATE.placement = m;
      const w = parseInt(localStorage.getItem(STORAGE_W_KEY) || "", 10);
      if (w >= 280 && w <= 860) {
        setDockCssVar("--ai-dock-w", w + "px");
      }
      const h = parseInt(localStorage.getItem(STORAGE_H_KEY) || "", 10);
      if (h >= 190 && h <= 640) {
        setDockCssVar("--ai-dock-h", h + "px");
      }
      const fw = parseInt(localStorage.getItem(STORAGE_FW_KEY) || "", 10);
      if (fw >= 300 && fw <= 760) {
        setDockCssVar("--ai-float-w", fw + "px");
      }
      const fh = parseInt(localStorage.getItem(STORAGE_FH_KEY) || "", 10);
      if (fh >= 300 && fh <= 820) {
        setDockCssVar("--ai-float-h", fh + "px");
      }
      const fx = parseInt(localStorage.getItem(STORAGE_FX_KEY) || "", 10);
      const fy = parseInt(localStorage.getItem(STORAGE_FY_KEY) || "", 10);
      if (isFinite(fx) && isFinite(fy) && fx >= 0 && fy >= 0) {
        const clampedX = Math.max(8, Math.min((window.innerWidth || 1440) - 320, fx));
        const clampedY = Math.max(8, Math.min((window.innerHeight || 900) - 260, fy));
        setDockCssVar("--ai-float-x", clampedX + "px");
        setDockCssVar("--ai-float-y", clampedY + "px");
        STATE.floatCustomPos = true;
      }
    } catch (_e) {
      /* localStorage disabled */
    }
  }

  function savePref(key, val) {
    try {
      localStorage.setItem(key, String(val));
    } catch (_e) {
      /* ignore */
    }
  }

  function openAiSettings() {
    if (isMobileViewport() && STATE.open) close();
    const K = window.KaskadPanel;
    if (K && typeof K.goNav === "function") {
      K.goNav("settings", { tab: "bot" });
      return;
    }
    window.dispatchEvent(new CustomEvent("kaskad:open-ai-settings"));
  }

  function detectActiveRoute() {
    const K = window.KaskadPanel;
    if (K && typeof K.navState === "function") {
      try {
        const ns = K.navState();
        if (ns && ns.page) {
          const p = String(ns.page).toLowerCase();
          if (p === "ugroups" || p === "templates") return { key: "people", raw: JSON.stringify(ns) };
          if (p === "diag") return { key: "overview", raw: JSON.stringify(ns) };
          if (Object.prototype.hasOwnProperty.call(ROUTE_CHIPS, p)) return { key: p, raw: JSON.stringify(ns) };
        }
      } catch (_e) { /* fallback to hash */ }
    }
    const rawHash = String((typeof location !== "undefined" && location.hash) || "").replace(/^#/, "");
    const pagePart = rawHash.split("?")[0].split("/")[0].trim().toLowerCase();
    if (pagePart === "ugroups" || pagePart === "templates") {
      return { key: "people", raw: "#" + rawHash };
    }
    if (pagePart === "diag") {
      return { key: "overview", raw: "#" + rawHash };
    }
    if (pagePart && Object.prototype.hasOwnProperty.call(ROUTE_CHIPS, pagePart)) {
      return { key: pagePart, raw: "#" + rawHash };
    }
    const main = typeof document !== "undefined" ? document.getElementById("main") : null;
    if (main && typeof main.querySelector === "function") {
      const vis = main.querySelector(".gx-page:not([hidden])");
      if (vis) {
        const dp = String(vis.getAttribute("data-page") || "").toLowerCase();
        if (dp && Object.prototype.hasOwnProperty.call(ROUTE_CHIPS, dp)) {
          return { key: dp, raw: "#" + dp };
        }
      }
    }
    return { key: "overview", raw: rawHash ? ("#" + rawHash) : "#overview" };
  }

  function currentPageContext() {
    return detectActiveRoute().raw;
  }

  // Suggestions can only select a known local draft. No history text becomes a command or argument.
  const COMMANDS = {
    health:"ov1", ping:"ov2", ssh:"", k3:"", terminal:"", logs:"", ip:"", dns:"st2", reserve:"sc3",
    traffic:"pp2", limits:"pp3", alerts:"", vps:"", pro:"", tickets:"", ports:"fw2", rules:"rl1",
    backup:"st3", protocols:"ib1", summary:"",
  };
  const commandKnown = id => typeof id === "string" && Object.prototype.hasOwnProperty.call(COMMANDS, id);
  function draftCommand(id) {
    const ref = COMMANDS[id];
    const label = tr(ref ? "aip.ch." + ref + "L" : "aip.cmd." + id);
    const text = id === "k3" ? "/ssh k3" : id === "ssh" || id === "terminal" ? "/" + id :
      tr(ref ? "aip.ch." + ref + "P" : "aip.cmd." + id + "P");
    return {id, label, text};
  }

  function rankedDrafts() {
    const order = STATE.suggested.map(step=>step.id);
    const recent = STATE.status?.config?.memory_enabled === false || STATE.status?.memory?.enabled === false
      ? [] : (STATE.status?.history || []).slice(-4).reverse();
    const topics = [
      [/iwtsy|блокиров|\bip\b|недоступ|unreach/i, "ip", "ping"],
      [/ssh|журнал|ошибк|logs?|error/i, "ssh", "logs"],
      [/потер|пинг|latency|packet|ping/i, "ping", "reserve"],
      [/домен|поддомен|сертификат|domain|dns|tls/i, "dns", "pro"],
      [/тикет|поддержк|ticket/i, "tickets"],
      [/vps|aeza|хостинг|hosting/i, "vps", "ip"],
      [/уведомлен|порог|alert|notif/i, "alerts"],
      [/квот|лимит|трафик|quota|traffic/i, "limits", "traffic"],
    ];
    for (const entry of recent) {
      if (!["user","assistant"].includes(entry.role)) continue;
      const match = topics.find(([re]) => re.test(String(entry.content || entry.text || "").slice(-1200)));
      if (match) order.push(...match.slice(1));
    }
    const route = detectActiveRoute();
    const defaults = {overview:["health","ping"],exits:["ping","ssh","vps"],settings:["backup","alerts"],
      people:["traffic","limits"],inbounds:["protocols","dns"],forwards:["ports"],scheme:["reserve"],rules:["rules"]};
    const tab = (window.location?.hash || "").match(/[?&]tab=(events|notify|partners|bot|site)\b/)?.[1];
    if (tab) order.push(...({events:["alerts","health"],notify:["alerts"],partners:["vps","tickets"],bot:["backup"],site:["dns"]})[tab]);
    order.push(...(defaults[route.key] || []), ...Object.keys(COMMANDS));
    return [...new Set(order)].filter(commandKnown).map(draftCommand);
  }

  function commandMenu(input) {
    const list = mk("div", {id:"aiCommandList", role:"listbox", "aria-label":tr("aip.commands")});
    const title = mk("strong");
    const hint = mk("span", {class:"w2-ai-cmd-keys", text:tr("aip.cmdKeys")});
    const panel = mk("div", {class:"w2-ai-commands",hidden:true}, [mk("div", {class:"w2-ai-cmd-header"}, [title,hint]), list]);
    const toggle = mk("button", {id:"aiCommands",type:"button",class:"w2-ai-cmd-toggle",
      "aria-label":tr("aip.commands"),"aria-controls":list.id,"aria-expanded":"false",title:tr("aip.cmdTip")}, [svgIcon("plus")]);
    input.setAttribute("aria-controls",list.id);
    input.setAttribute("aria-autocomplete","list");
    let items = [], index = 0;
    const hide = () => {
      panel.hidden = true;
      toggle.setAttribute("aria-expanded","false");
      input.removeAttribute("aria-activedescendant");
      items = [];
      list.replaceChildren();
    };
    function choose(item) {
      if (!item || input.readOnly || dictation || !isAuthenticatedPanel()) return;
      const draft = input.value.trim();
      // Opening the menu on an existing draft preserves it as a clarification.
      const extra = draft.startsWith("/") ? draft.replace(/^\/\S*\s*/, "") : draft;
      if (item.id === "swap" && input.value) return;
      if (extra && ["ssh","k3","terminal"].includes(item.id)) {
        if (item.id === "terminal") { hide(); openTerminal(); return; }
        if (item.id !== "ssh" || !/^(k3|n-[a-f0-9]{8})$/i.test(extra)) return;
      }
      input.value = item.text + (extra ? (item.id === "ssh" ? " " : "\n" + tr("aip.cmdScope") + " — ") + extra : "");
      hide();
      resizeInput();
      input.focus();
      input.setSelectionRange(input.value.length,input.value.length);
    }
    function mark(i) {
      if (!items.length) return;
      index = (i+items.length)%items.length;
      const selected = list.children[index];
      for (const row of list.children) row.setAttribute("aria-selected",String(row===selected));
      input.setAttribute("aria-activedescendant",selected.id);
      if (selected.offsetTop < list.scrollTop) list.scrollTop = selected.offsetTop;
      else if (selected.offsetTop+selected.offsetHeight > list.scrollTop+list.clientHeight)
        list.scrollTop = selected.offsetTop+selected.offsetHeight-list.clientHeight;
    }
    function show(manual=false) {
      const value = input.value.trimStart();
      if (input.readOnly || dictation || !isAuthenticatedPanel() || (!manual && !/^\/[^\s]*$/.test(value))) return hide();
      const query = value.startsWith("/") ? value.slice(1).toLowerCase().split(/\s/)[0] : "";
      const needle = query === "sss" ? "ssh" : query;
      const extra = value && !value.startsWith("/");
      items = rankedDrafts().filter(c => (!extra || !["ssh","k3","terminal"].includes(c.id)) &&
        (c.id.includes(needle) || c.label.toLowerCase().includes(needle)));
      if (needle) {
        const score = c => c.id === needle ? 0 : c.id.startsWith(needle) ? 1 : 2;
        items.sort((a,b)=>score(a)-score(b));
      }
      title.textContent = !needle && STATE.suggested.some(step=>step.id===items[0]?.id) ? tr("aip.cmdNext") : tr("aip.commands");
      list.replaceChildren(...items.map((c,i)=>{
        const row = mk("button", {id:"aiCmd-"+c.id,role:"option",type:"button",tabindex:"-1",
          title:c.text,onclick:()=>choose(c),onmousedown:e=>e.preventDefault()},
          [mk("code",{text:"/"+c.id}),mk("span",{text:c.label})]);
        row.addEventListener("pointermove",e=>{ if(e.pointerType==="mouse" && (e.movementX || e.movementY)) mark(i); });
        return row;
      }));
      if (!items.length) list.appendChild(mk("div",{class:"w2-ai-cmd-empty",text:tr("aip.cmdNone")}));
      panel.hidden = false;
      toggle.setAttribute("aria-expanded","true");
      list.scrollTop = 0;
      input.removeAttribute("aria-activedescendant");
      mark(0);
    }
    toggle.addEventListener("click",()=>{ input.focus(); if(panel.hidden) show(true); else hide(); });
    input.addEventListener("input",e=>{ if(!e.isComposing) show(); });
    input.addEventListener("compositionend",()=>show());
    document.addEventListener("pointerdown",ev=>{
      if(!panel.hidden && ev.target!==input && !panel.contains(ev.target) && !toggle.contains(ev.target)) hide();
    });
    document.addEventListener("focusin",ev=>{
      if(!panel.hidden && ev.target!==input && !panel.contains(ev.target) && ev.target!==toggle) hide();
    });
    function press(ev) {
      if (ev.isComposing || ev.ctrlKey || ev.metaKey || ev.altKey || ev.shiftKey || input.readOnly) return false;
      // Caps Lock accepts only the first follow-up shown under the latest AI reply.
      // Search results, page defaults and past conversations are never a fallback.
      if (ev.key === "CapsLock") {
        if (ev.repeat || STATE.busy || !STATE.open || input.value || !STATE.suggested.length) return false;
        ev.preventDefault();
        choose(STATE.suggested[0]);
        return true;
      }
      if (panel.hidden) return false;
      if (ev.key==="Escape") hide();
      else if (ev.key==="ArrowUp" || ev.key==="ArrowDown") mark(index+(ev.key==="ArrowUp"?-1:1));
      else if (["Tab","Enter"].includes(ev.key)) {
        if (!items.length && ev.key==="Tab") {hide();return false;}
        if (!ev.repeat) choose(items[index]);
      } else return false;
      ev.preventDefault();
      return true;
    }
    return {panel,toggle,hide,show,choose,press};
  }

  function buildContextChips() {
    const routeInfo = detectActiveRoute();
    STATE.activeRouteKey = routeInfo.key;
    const pairs = ROUTE_CHIPS[routeInfo.key] || ROUTE_CHIPS.overview;
    const routeChips = pairs.map((pair) => ({
      kind: "normal",
      label: tr(pair[0]),
      prompt: tr(pair[1]),
    }));

    const out = [];
    const serverChips = (STATE.status && Array.isArray(STATE.status.smart_chips)) ? STATE.status.smart_chips : [];
    for (let i = 0; i < serverChips.length; i += 1) {
      const sc = serverChips[i];
      if (sc && sc.kind === "warn" && sc.label && !/^[a-z0-9]+_[a-z0-9_]+$/.test(sc.label)) {
        out.push(sc);
        break;
      }
    }
    if (routeInfo.key === "overview" || routeInfo.key === "exits") {
      out.push({ kind: "normal", label: tr("aip.ssh"), prompt: "/ssh" });
    }
    for (let j = 0; j < routeChips.length && out.length < 3; j += 1) {
      out.push(routeChips[j]);
    }
    return out.slice(0, 3);
  }

  function syncSidebarCompactRail(compact) {
    const root = document.documentElement;
    const side = document.getElementById("side");
    if (compact) {
      if (root.getAttribute("data-ai-compact") !== "1") {
        STATE.savedDataNav = root.getAttribute("data-nav");
        STATE.savedSideIcons = Boolean(side && side.classList && side.classList.contains("gx-side--icons"));
      }
      root.setAttribute("data-ai-compact", "1");
      root.setAttribute("data-nav", "icons");
      if (side && side.classList) side.classList.add("gx-side--icons");
    } else if (root.getAttribute("data-ai-compact") === "1") {
      root.removeAttribute("data-ai-compact");
      if (STATE.savedDataNav) root.setAttribute("data-nav", STATE.savedDataNav);
      else root.removeAttribute("data-nav");
      if (side && side.classList && !STATE.savedSideIcons) side.classList.remove("gx-side--icons");
      STATE.savedDataNav = null;
      STATE.savedSideIcons = null;
    }
  }

  function applyLayoutState() {
    if (!DOM) return;
    const authed = isAuthenticatedPanel();
    if (!authed && (STATE.open || STATE.status || STATE.loadedOnce || dictation || STATE.busy)) {
      STATE.session = (STATE.session || 0) + 1;
      STATE.open = false;
      STATE.scrollOnOpen = false;
      STATE.status = null;
      STATE.suggested = [];
      DOM.commands.hide();
      STATE.nodeReturn = "";
      STATE.loadedOnce = STATE.busy = STATE.pendingVoiceFlag = false;
      DOM.busy.hidden = true;
      DOM.busy.replaceChildren();
      dictation?.cancel();
      if (DOM.input) DOM.input.value = "";
      if (DOM.sendBtn) DOM.sendBtn.disabled = false;
      if (DOM.msgs) DOM.msgs.replaceChildren();
    }
    if (DOM.trigBtn) {
      DOM.trigBtn.hidden = !authed;
      DOM.trigBtn.setAttribute("aria-expanded", STATE.open ? "true" : "false");
    }

    const dockMode = STATE.open ? STATE.placement : "closed";
    DOM.work.setAttribute("data-dock", dockMode);
    if (document.documentElement) {
      if (STATE.open) document.documentElement.setAttribute("data-ai-dock", dockMode);
      else document.documentElement.removeAttribute("data-ai-dock");
    }
    DOM.dock.hidden = !STATE.open;
    DOM.dock.setAttribute("data-sheet", STATE.sheet);
    if (STATE.placement === "float" && STATE.floatCustomPos && !isMobileViewport()) {
      DOM.dock.setAttribute("data-float-pos", "custom");
    } else {
      DOM.dock.removeAttribute("data-float-pos");
    }

    const showSplit = STATE.open && !isMobileViewport() && STATE.placement !== "float";
    DOM.splitter.hidden = !showSplit;

    const compactSide = STATE.open && !isMobileViewport() && (STATE.placement === "right" || STATE.placement === "left");
    syncSidebarCompactRail(compactSide);

    Object.keys(DOM.menuItems).forEach((mode) => {
      const btn = DOM.menuItems[mode];
      if (mode === STATE.placement) btn.classList.add("is-active");
      else btn.classList.remove("is-active");
    });
  }

  function setPlacement(mode) {
    if (PLACEMENTS.indexOf(mode) < 0 || !isAuthenticatedPanel()) return;
    STATE.placement = mode;
    savePref(STORAGE_MODE_KEY, mode);
    closeMenu();
    if (!STATE.open) STATE.open = true;
    applyLayoutState();
  }

  function closeMenu() {
    if (!DOM || !DOM.menu) return;
    DOM.menu.hidden = true;
    DOM.menuBtn.setAttribute("aria-expanded", "false");
  }

  function toggleMenu(ev) {
    if (ev) ev.stopPropagation();
    if (!DOM) return;
    const next = DOM.menu.hidden;
    DOM.menu.hidden = !next;
    DOM.menuBtn.setAttribute("aria-expanded", next ? "true" : "false");
  }

  function currentActiveMode() {
    const cfg = STATE.status && STATE.status.config;
    if (cfg && cfg.mode) return String(cfg.mode);
    if (DOM && DOM.modeSel && DOM.modeSel.value) return String(DOM.modeSel.value);
    return "operator";
  }

  function showModeAccess(mode) {
    if (DOM.roBar) {
      DOM.roBar.hidden = mode !== "autopilot";
      DOM.roBar.children[0].textContent = tr(mode === "autopilot" ? "aip.sshActive" :
        mode === "helper" ? "aip.roBanner" : "aip.operatorBanner");
      DOM.modeSel.title = DOM.roBar.children[0].textContent;
    }
  }

  function openTerminal() {
    const K = window.KaskadPanel;
    if (!K?.openDialog || !isAuthenticatedPanel()) return;
    const session = STATE.session;
    let closed = false, timer, previous, seq = 0;
    const runs = mk("div"), log = mk("div", {class:"w2-ai-events", role:"log"}),
      grants = mk("details"), notice = mk("div", {role:"status", text:tr("aip.confirmBusy")});
    const live = mk("div", {class:"w2-ai-console", role:"log", tabindex:"0"});
    const history = mk("button", {type:"button", text:tr("aip.history")});
    const watch = mk("button", {type:"button", text:"SSH"});
    const operate = mk("button", {type:"button", text:tr("aip.pty.tab"), hidden:true});
    const objective = mk("textarea", {class:"gx-input", rows:3, maxlength:4000, placeholder:tr("aip.pty.example")});
    objective.value = DOM?.input?.value?.trim() || "";
    const field = (key, input) => mk("label", {}, [tr("aip.pty." + key), input]);
    const secret = () => mk("input", {type:"password", autocomplete:"off", class:"gx-input", spellcheck:false});
    const panelPassword = secret(), sshPassword = secret();
    const account = mk("input", {class:"gx-input", value:"root", autocapitalize:"none", autocomplete:"off", spellcheck:false});
    const credentials = mk("div",{class:"w2-ai-pty-auth"},[field("user",account),field("pass",sshPassword)]);
    const access = mk("small");
    const launch = mk("button",{type:"button",class:"w2-ai-cbtn",text:tr("aip.pty.launch"),disabled:true});
    const setup = mk("div",{class:"w2-ai-pty-setup"},[field("objective",objective),credentials,access,
      field("confirm",panelPassword),mk("small",{text:tr("aip.pty.notice")}),launch]);
    const screen = mk("div",{class:"w2-ai-console",role:"log",tabindex:"0",hidden:true});
    const phase = mk("strong",{role:"status"});
    const halt = mk("button",{type:"button",class:"w2-ai-cbtn"});
    const taskRow = mk("div",{class:"w2-ai-ops-row w2-ai-pty-state",hidden:true},[phase,halt]);
    const taskPane = mk("div",{class:"w2-ai-pty",hidden:true},[setup,screen]);
    let task = null, launching = false, ignored = "", page = "ssh", rendered = "", enabled = false;
    const keys = new Set();
    const activeTask = () => task && !task.finished;
    const stopTask = id => apiJson("POST", "/api/gw/ai/terminal", {action:"stop",id});
    const clearPasswords = () => { panelPassword.value = sshPassword.value = ""; };
    const target = mk("select", {class:"gx-input", "aria-label":tr("aip.sshServer")});
    const check = mk("button", {type:"button", class:"w2-ai-cbtn", text:tr("aip.sshCheck"), disabled:true});
    const toolbar = mk("div", {class:"w2-ai-ssh-bar"}, [target, check]);
    const sshRuns = mk("div");
    let checking = false, targetsLoaded = false, sshBusy = false;
    const syncCheck = () => {
      const badge = toolbar.querySelector("[data-server-country]");
      if (target.value && K.countryBadge && badge?.dataset.serverCountry !== target.value) {
        badge?.remove();
        toolbar.prepend(K.countryBadge(target.value));
      }
      target.disabled = checking || !targetsLoaded || launching || !!activeTask();
      check.disabled = target.disabled || sshBusy || !target.value;
      check.textContent = tr(checking ? "aip.sshRunning" : "aip.sshCheck");
      const remote = target.value !== "k3", key = keys.has(target.value);
      credentials.hidden = !remote;
      access.textContent = tr(remote ? key ? "aip.pty.key" : "aip.pty.ssh" : "aip.pty.local");
      launch.disabled = !enabled || target.disabled || sshBusy || !target.value || !objective.value.trim() ||
        !panelPassword.value || (remote && (!account.value.trim() || (!key && !sshPassword.value)));
      launch.textContent = tr(launching ? "aip.pty.connecting" : "aip.pty.launch");
    };
    target.onchange = () => { clearPasswords(); syncCheck(); };
    setup.addEventListener("input",syncCheck);
    syncCheck();
    const switchView = view => {
      page = view;
      const showLog = page === "log", showTask = page === "task";
      log.hidden = runs.hidden = grants.hidden = !showLog;
      live.hidden = sshRuns.hidden = showLog || showTask;
      toolbar.hidden = showLog || (showTask && !!task);
      check.hidden = showTask;
      taskPane.hidden = !showTask;
      taskRow.hidden = !task || (!showTask && task.finished);
      if (!showTask) clearPasswords();
      operate.setAttribute("aria-pressed",String(showTask));
      history.setAttribute("aria-pressed",String(showLog));
      watch.setAttribute("aria-pressed",String(!showLog && !showTask));
      if (showLog) log.scrollTop = log.scrollHeight;
      else if (showTask) screen.scrollTop = screen.scrollHeight;
      else live.scrollTop = live.scrollHeight;
      syncCheck();
    };
    history.onclick = () => switchView("log");
    watch.onclick = () => switchView("ssh");
    operate.onclick = () => switchView("task");
    switchView("ssh");
    const tabs = mk("div", {class:"w2-ai-terminal-tabs"}, [watch,operate,history]);
    const content = mk("div", {class:"w2-ai-ops"}, [tabs, taskRow, toolbar, sshRuns, runs, notice, taskPane, live, log, grants]);
    K.openDialog({title:tr("aip.terminal"), size:"md", ape:false, blocks:[content],
      onClose:() => {
        closed = true;
        clearTimeout(timer);
        clearPasswords();
        if (activeTask()) stopTask(task.id);
      }});
    const alive = () => !closed && session === STATE.session && isAuthenticatedPanel();
    const showTask = current => {
      const initial = !task || task.id !== current?.id;
      task = current;
      taskRow.hidden = !task || (page !== "task" && task.finished);
      setup.hidden = !!task;
      screen.hidden = !task;
      toolbar.hidden = page === "log" || (page === "task" && !!task);
      if (!task) { rendered = ""; screen.replaceChildren(); return; }
      if (initial && !task.finished) { clearPasswords(); switchView("task"); }
      const label = task.finished ? tr("aip.state."+task.phase) :
        tr(task.phase === "stopping" ? "aip.stopping" : "aip.pty."+task.phase);
      phase.textContent = (task.user ? task.user+"@"+task.target : tr("aip.sshHere"))+" · "+label;
      halt.textContent = tr(task.finished ? "aip.pty.new" : "aip.stop");
      halt.disabled = task.phase === "stopping";
      halt.classList.toggle("is-stop", !task.finished);
      const next = JSON.stringify([task.lines,task.reason]);
      if (!initial && rendered === next) return;
      rendered = next;
      const sticky = initial || screen.scrollHeight - screen.scrollTop - screen.clientHeight < 42;
      const pos = screen.scrollTop;
      screen.replaceChildren(...task.lines.map(l => mk("div",{
        class:l.kind, text:l.kind === "command" ? "$ "+l.text : l.kind === "exit" ? "exit "+l.text : l.text
      })));
      if (task.reason) screen.append(mk("div",{class:"error",text:tr("aip.pty.err."+task.reason)}));
      screen.scrollTop = sticky ? screen.scrollHeight : pos;
    };
    halt.onclick = async () => {
      if (!task || !alive()) return;
      if (task.finished) {
        ignored = task.id;
        objective.value = "";
        showTask(null);
        syncCheck();
        objective.focus();
        return;
      }
      halt.disabled = true;
      const res = await stopTask(task.id);
      if (!alive()) return;
      if (!res.ok && activeTask()) notice.textContent = res.error || tr("aip.stopError");
      poll();
    };
    launch.onclick = async () => {
      if (!alive() || launch.disabled || launching || page !== "task") return;
      launching = true;
      syncCheck();
      notice.textContent = "";
      const remote = target.value !== "k3";
      const request = apiJson("POST", "/api/gw/ai/terminal?lang="+detectLang(), {
        action:"start", target:target.value, objective:objective.value.trim(), password:panelPassword.value,
        ssh_user:remote ? account.value.trim() : "", ssh_password:remote ? sshPassword.value : ""
      });
      clearPasswords();
      const res = await request.catch(() => ({}));
      launching = false;
      if (!alive()) { if (res.live_task) stopTask(res.live_task.id); return; }
      if (res.ok && res.live_task) {
        showTask(res.live_task);
        switchView("task");
      } else notice.textContent = res.error || tr(res.reason ? "aip.pty.err."+res.reason : "aip.errNet");
      syncCheck();
      poll();
    };
    check.onclick = async () => {
      if (!alive() || check.disabled || !/^(k3|n-[0-9a-f]{8})$/.test(target.value)) return;
      checking = true;
      syncCheck();
      notice.textContent = "";
      const id = target.value;
      const result = apiJson("POST", "/api/gw/ai/chat", {text:"/ssh " + id, source:"text", lang:detectLang()});
      poll();
      try {
        const res = await result;
        if (!alive()) return;
        if (!res.ok || res.ssh_target !== id) notice.textContent = res.error || res.reply || tr("aip.sshFail");
      } catch (_) {
        if (alive()) notice.textContent = tr("aip.errNet");
      } finally {
        checking = false;
        if (alive()) { syncCheck(); poll(); }
      }
    };
    const action = (op, id, label) => mk("button", {
      type:"button", class:"w2-ai-cbtn", text:tr("aip." + label),
      onclick:async ev => {
        const btn = ev.currentTarget;
        if (!alive() || btn.disabled) return;
        if (op === "rollback" && !(await K.confirmDialog({title:tr("aip.undo"), text:tr("aip.undoAsk")}))) return;
        if (!alive()) return;
        btn.disabled = true;
        const r = op === "rollback" ?
          await apiJson("POST", "/api/gw/ai/rollback", {rollback_id:id, lang:detectLang()}) :
          await apiJson("POST", "/api/gw/ai/activity", {action:op, id});
        if (!alive()) return;
        notice.textContent = r.reply || r.error || tr(r.ok ? "aip." + label + "Ok" : "aip.errNet");
        if (!r.ok) btn.disabled = false;
        poll();
      }
    });
    const row = (...kids) => mk("div", {class:"w2-ai-ops-row"}, kids);
    async function poll() {
      clearTimeout(timer);
      if (!alive()) return;
      const request = ++seq;
      const doc = document.hidden ? null : await apiJson("GET", "/api/gw/ai/activity?live=1&lang=" + detectLang() + (targetsLoaded ? "" : "&targets=1")).catch(() => ({ok:false}));
      if (!alive() || request !== seq) return;
      timer = setTimeout(poll, checking || activeTask() || doc?.runs?.length ? 400 : 1800);
      if (!doc) return;
      if (!doc.ok) { notice.textContent = doc.error || tr("aip.errNet"); return; }
      const sessions = (doc.terminal || []).filter(r => /^(k3|n-[0-9a-f]{8})$/.test(r.target));
      const active = sessions.filter(r => !r.finished);
      if (!targetsLoaded && Array.isArray(doc.ssh_targets)) {
        const nodes = doc.ssh_targets.filter(n => /^n-[0-9a-f]{8}$/.test(n.id));
        nodes.filter(n => n.has_identity).forEach(n => keys.add(n.id));
        const options = nodes.map(n => mk("option", {value:n.id, text:[n.id,
          ...n.products.map(p => p === "goamnezia" ? "goAmnezia" : "goVLESS")].join(" · ")}));
        if (doc.ssh_targets.some(n => n.id === "k3")) options.push(mk("option", {value:"k3", text:tr("aip.sshHere")}));
        target.replaceChildren(...options);
        if (options.some(o => o.value === sessions[0]?.target)) target.value = sessions[0].target;
        targetsLoaded = true;
      }
      sshBusy = active.length > 0;
      enabled = !!doc.terminal_enabled;
      operate.hidden = !enabled && !doc.live_task;
      if (!launching) showTask(doc.live_task?.id === ignored ? null : doc.live_task || null);
      if (operate.hidden && page === "task") switchView("ssh");
      syncCheck();
      const next = JSON.stringify([doc.events.at(-1)?.id, doc.runs, doc.grants, sessions]);
      if (next === previous) return;
      if (!previous) notice.textContent = "";
      previous = next;
      runs.replaceChildren(...doc.runs.map(r => {
        const last = [...doc.events].reverse().find(e => e.run === r.id);
        return row(mk("strong",{text:last?.text || r.channel}), r.stop ? tr("aip.stopping") : action("stop",r.id,"stop"));
      }));
      if (!doc.runs.length) runs.append(mk("strong",{text:tr("aip.idle")}));
      sshRuns.replaceChildren(...active.map(r => row(mk("strong",{text:tr("aip.sshRunning")+" · "+r.target}),
        doc.runs.some(a => a.id === r.id && a.stop) ? tr("aip.stopping") : action("stop",r.id,"stop"))));
      const stick = live.scrollHeight - live.clientHeight - live.scrollTop < 38;
      const offset = live.scrollTop;
      const output = [];
      for (const run of sessions) {
        const host = run.target === "k3" ? tr("aip.sshHere") : "SSH · " + run.target;
        output.push(mk("div",{class:"stamp",text:host+" · "+new Date(run.start*1000).toLocaleTimeString(detectLang())}));
        for (const l of run.lines) {
          if (l.kind === "action" && run.target !== "k3") continue;
          const text = l.kind === "ssh" ? "$ ssh kaskad@" + run.target + " " + l.text :
            l.kind === "command" ? "$ " + l.text : l.kind === "action" ? "› " + l.text :
            l.kind === "exit" ? "exit " + l.text : l.text;
          output.push(mk("div",{class:l.kind,text}));
        }
        if (run.finished) output.push(mk("div",{class:run.state,text:tr("aip.state."+run.state)+" · "+new Date(run.finished*1000).toLocaleTimeString(detectLang())}));
      }
      if (!output.length) output.push(mk("div",{class:"stamp",text:tr("aip.awaitCommand")}));
      if (active.length) output.push(mk("span",{class:"command",text:"▍"}));
      live.replaceChildren(...output);
      live.scrollTop = stick ? live.scrollHeight : offset;
      const nearEnd = log.scrollHeight - log.clientHeight - log.scrollTop < 32;
      const pos = log.scrollTop;
      log.replaceChildren(...doc.events.map(e => {
        const at = new Date(e.ts*1000);
        const item = row(mk("time",{text:at.toLocaleTimeString(detectLang()), title:at.toLocaleString(detectLang())}),
          mk("span",{text:e.text}), mk("small",{text:tr("aip.state." + e.state), title:e.channel}),
          e.rollback ? action("rollback",e.rollback,"undo") : null);
        item.dataset.state = e.state;
        return item;
      }));
      log.scrollTop = nearEnd ? log.scrollHeight : pos;
      grants.replaceChildren(mk("summary",{text:tr("aip.grants") + " · " + doc.grants.length}),
        ...doc.grants.map(g => row(mk("span",{text:g.summary}), action("revoke",g.id,"revoke"))));
      if (!doc.grants.length) grants.append(mk("p",{text:tr("aip.noGrants")}));
    }
    poll();
  }

  function updateHeaderFromStatus() {
    if (!DOM) return;
    const st = STATE.status;
    const dot = DOM.trigDot;
    if (dot) {
      dot.className = "w2-ai-trig__dot";
      if (st && st.configured) {
        dot.classList.add(st.config && st.config.mode === "autopilot" ? "w2-ai-trig__dot--auto" : "w2-ai-trig__dot--on");
      }
    }
    const modeVal = (st && st.config && st.config.mode) ? st.config.mode : (DOM.modeSel.value || "operator");
    DOM.modeSel.value = modeVal;
    showModeAccess(modeVal);

    if (!st || !st.config || !st.configured) {
      DOM.subLine.textContent = tr("aip.sub.unconf");
      DOM.modelName.textContent = tr("aip.settings");
    } else {
      const mdl = st.config.model || st.config.provider || "AI";
      DOM.modelName.textContent = mdl;
      const memOn = st.config.memory_enabled !== false && (!st.memory || st.memory.enabled !== false);
      const memTxt = tr(memOn ? "aip.mem.on" : "aip.mem.off");
      const route = st.route || {};
      const cleanExit = cleanExitLabel(route.exit_label);
      if (route.via === "exit" && cleanExit) {
        DOM.subLine.textContent = tr("aip.sub.viaExit", { model: mdl, exit: cleanExit, mem: memTxt });
      } else {
        const key = route.via === "direct" ? "aip.sub.direct" :
          route.via === "unavailable" ? "aip.sub.unavailable" :
          ["proxy", "custom", "exit"].includes(route.via) ? "aip.sub.proxy" : "";
        DOM.subLine.textContent = key ? tr(key, { model: mdl, mem: memTxt }) : mdl + " · " + memTxt;
      }
    }
    DOM.modelBtn.title = DOM.subLine.textContent;
    renderChips(buildContextChips());
  }

  function showQuick(show) {
    DOM.welcome.hidden = !show;
    DOM.msgs.hidden = show;
    DOM.quick.setAttribute("aria-expanded", String(show));
  }

  function renderChips(chips) {
    if (!DOM) return;
    DOM.chips.replaceChildren();
    const list = Array.isArray(chips) ? chips.slice(0, 3) : [];
    DOM.back.hidden = !STATE.nodeReturn;
    DOM.back.textContent = STATE.nodeReturn;
    list.forEach((c,i) => {
      if (!c || !c.label) return;
      const cls = "w2-ai-chip" + (c.kind === "warn" ? " w2-ai-chip--warn" : "");
      const kids = [svgIcon(c.prompt === "/ssh" ? "server" : i===2 ? "route" : "pulse"),
        mk("span", { text: c.label }), svgIcon("arrow")];
      const btn = mk(
        "button",
        {
          type: "button",
          class: cls,
          title: c.prompt || c.label,
          onclick: () => {
            if (STATE.busy || dictation) return;
            if (c.prompt === "/ssh") return sendPrompt("/ssh", "text");
            if (!DOM.input.value.trim()) {
              DOM.input.value = c.prompt || c.label;
              STATE.pendingVoiceFlag = false;
              resizeInput();
            }
            if (DOM.msgs.childElementCount) showQuick(false);
            DOM.input.focus();
          },
        },
        kids
      );
      DOM.chips.appendChild(btn);
    });
  }

  function briefList(briefs, live=false) {
    const lines = Array.isArray(briefs) ? briefs.filter(s=>typeof s==="string" && s.trim()).slice(0,6) : [];
    if (!lines.length) return null;
    return mk("details",{class:"w2-ai-briefs",open:live}, [
      mk("summary",{text:tr("aip.briefs")}),
      mk("ol",{},lines.map(s=>mk("li",{text:s}))),
    ]);
  }

  // Assistant output is untrusted. Only build local DOM elements, including in table cells.
  function renderAnswer(parent, raw) {
    const inline = (node, value) => {
      value.split(/(\*\*[^*\n]{1,240}\*\*|\x60[^\x60\n]{1,240}\x60)/g).forEach((s,i) => {
        if (!(i%2)) node.appendChild(document.createTextNode(s));
        else if (s.startsWith("**")) node.appendChild(mk("strong",{text:s.slice(2,-2)}));
        else node.appendChild(mk("code",{text:s.slice(1,-1)}));
      });
    };
    const lines = raw.split(/\r?\n/);
    const cells = s => s.trim().slice(1,-1).split("|").map(c => c.trim());
    const row = s => s && /^\s*\|.*\|\s*$/.test(s);
    let fenced = false;
    for (let i=0; i<lines.length; i++) {
      const line = lines[i];
      if (/^\s*\x60{3}/.test(line)) {
        fenced = !fenced;
        continue;
      }
      if (fenced) parent.appendChild(mk("code",{text:line}));
      else if (row(line) && row(lines[i+1]) && cells(lines[i+1]).every(c => /^:?-{3,}:?$/.test(c))
               && cells(line).length === cells(lines[i+1]).length) {
        const table = mk("table"), wrap = mk("div",{class:"w2-ai-table",tabindex:"0"});
        const add = (tag, values) => {
          const tr = mk("tr");
          for (const value of values) {
            const td = mk(tag);
            inline(td,value);
            tr.appendChild(td);
          }
          table.appendChild(tr);
        };
        const headers = cells(line);
        add("th", headers);
        i++;
        while (row(lines[i+1]) && cells(lines[i+1]).length === headers.length) add("td",cells(lines[++i]));
        wrap.appendChild(table);
        parent.appendChild(wrap);
        if (lines[i+1] === "") i++;
        continue;
      } else if (/^#{1,6}\s+/.test(line)) {
        const heading = mk("strong");
        inline(heading,line.replace(/^#{1,6}\s+/,""));
        parent.appendChild(heading);
      } else if (line.startsWith("> ")) {
        const note = mk("span",{class:"w2-ai-quote"});
        inline(note,line.slice(2));
        parent.appendChild(note);
      } else inline(parent,line.replace(/^[-*] /,"• "));
      if (i+1<lines.length) parent.appendChild(document.createTextNode("\n"));
    }
  }

  function appendMessageBubble(opts, replace) {
    if (!DOM) return null;
    showQuick(false);
    const role = opts.role === "user" ? "user" : "ai";
    let suggested = role === "ai" && Array.isArray(opts.steps)
      ? [...new Set(opts.steps.filter(commandKnown))].slice(0, 2).map(draftCommand) : [];
    if (role === "ai") {
      const plans = (opts.swaps || [opts.swap]).filter(swap => swap && /^(k3|n-[0-9a-f]{8})$/.test(swap.target)
        && Number.isSafeInteger(swap.size_gib) && swap.size_gib>=2 && swap.size_gib<=swap.max_gib);
      suggested = plans.map(swap => ({id:"swap", label:tr("aip.swap",{size:swap.size_gib,target:swap.target==="k3"?"K3":swap.target}),
        text:"/ssh "+swap.target+" swap "+swap.size_gib})).concat(suggested.slice(0,Math.max(0,2-plans.length)));
    }
    const wrap = mk("div", { class: "w2-ai-msg w2-ai-msg--" + role });
    if (opts.outcome) wrap.appendChild(mk("div", {class:"w2-ai-outcome",text:opts.outcome}));

    if (role === "user" && opts.source === "voice") {
      wrap.appendChild(mk("span", { class: "w2-ai-msg__vtag", text: "🎤 " + tr("aip.voiceTag") }));
    }
    const serverList = role === "ai" && Array.isArray(opts.sshTargets);
    const notes = role === "ai" && briefList(opts.briefs);
    if (notes) wrap.appendChild(notes);
    const textNode = mk("div", { class: "w2-ai-msg__text" });
    const raw = serverList ? tr("aip.sshPick") : String(opts.text || "");
    if (role === "ai" && !opts.sshTarget) renderAnswer(textNode,raw);
    else textNode.textContent = raw;
    wrap.appendChild(textNode);
    if (serverList || (role === "ai" && /^(k3|n-[a-f0-9]{8})$/.test(opts.sshTarget || ""))) {
      const controls = mk("div", { class: "w2-ai-servers" });
      const button = (label, command) => controls.appendChild(mk("button", {
        type: "button", class: "w2-ai-cbtn", text: label,
        onclick: () => sendPrompt(command, "text"),
      }));
      if (serverList) {
        opts.sshTargets.forEach((item) => {
          if (!item || !/^(k3|n-[a-f0-9]{8})$/.test(item.id)) return;
          const desc = (item.products || []).map((p) => p === "goamnezia" ? "goAmnezia" : "goVLESS");
          const badge = window.KaskadPanel?.countryBadge?.(item.id);
          const name = item.id === "k3" ? [tr("aip.sshLocal")] : [...desc,item.id];
          const btn = button([...(badge ? [] : countryLabels(item)), ...name].join(" · "), "/ssh " + item.id);
          if (badge) controls.appendChild(mk("div",{class:"w2-ai-target"},[badge,btn]));
        });
      } else {
        button(tr("aip.sshExplain"), tr("aip.sshPrompt", { target: opts.sshTarget }));
        if (opts.sshTarget !== "k3") {
          button(tr("aip.checkIp"), "/ssh " + opts.sshTarget + " check_ip");
          if (opts.canReplaceIp) button(tr("aip.replaceIp"), "/ssh " + opts.sshTarget + " replace_ip");
        }
        button(tr("aip.ssh"), "/ssh");
      }
      wrap.appendChild(controls);
    }

    if (Array.isArray(opts.trace) && opts.trace.length > 0) {
      const det = mk("details", { class: "w2-ai-trace" });
      const failed = opts.trace.filter(t => t.ok === false).length;
      const sum = mk("summary", { text: tr("aip.traceCount", { count: opts.trace.length }) +
        (failed ? " · " + tr("aip.traceFailed",{count:failed}) : "") });
      const ul = mk("ul", { class: "w2-ai-trace__list" });
      opts.trace.forEach((t) => {
        const mark = t.ok === false ? "✖ " : (t.pending_confirm ? "⏸ " : "✔ ");
        ul.appendChild(mk("li", { text: mark + humanizeTraceLabel(t) }));
      });
      det.appendChild(sum);
      det.appendChild(ul);
      wrap.appendChild(det);
    }

    if (role === "ai" && /^[a-f0-9]{16}$/.test(opts.exitTask || "") && window.KaskadPanel?.openNodeAdd) {
      wrap.appendChild(mk("button", { type: "button", class: "w2-ai-cbtn", text: tr("aip.exitTask"),
        onclick: () => {
          if (!isAuthenticatedPanel() || !STATE.open) return;
          close();
          window.KaskadPanel.openNodeAdd({ pilotId: opts.exitTask });
        } }));
    }
    if (role === "ai" && Array.isArray(opts.tabs) && opts.tabs.length && window.KaskadPanel?.openPartnerLogin) {
      const tabs = opts.tabs.slice(0, 6);
      const first = tabs[0];
      if (["adminvps", "aeza", "cloudvps"].includes(first?.provider)) {
        wrap.appendChild(mk("button", { type: "button", class: "w2-ai-cbtn",
          text: tr("aip.browserTabs") + " · " + tabs.length, onclick: () => {
            if (!isAuthenticatedPanel() || !STATE.open) return;
            close();
            window.KaskadPanel.openPartnerLogin(first.provider, "default", null,
              { mode: "browse", section: first.section, tabs: tabs.slice(1), fromAI: true });
          } }));
      }
    }
    if (Array.isArray(opts.deliveries) && opts.deliveries.length) {
      const files = mk("div", { class: "w2-ai-confirm", "data-private-result": "1" },
        [mk("strong", { text: tr("aip.privateResult") })]);
      opts.deliveries.forEach((item) => {
        if (!item || typeof item.body !== "string") return;
        const name = String(item.name || "profile.conf").replace(/[^a-zA-Z0-9._-]/g, "_").slice(0, 96);
        const field = mk("textarea", { rows: "3", readonly: true, spellcheck: "false", class: "gx-input", "aria-label": name });
        field.value = item.body;
        files.appendChild(mk("button", { type: "button", class: "w2-ai-cbtn", text: tr("aip.download") + " · " + name,
          onclick: () => {
            const url = URL.createObjectURL(new Blob([item.body], { type: "text/plain" }));
            const link = mk("a", { href: url, download: name });
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
          } }));
        files.appendChild(field);
      });
      files.appendChild(mk("button", { type: "button", class: "w2-ai-cbtn", text: tr("aip.dismiss"), onclick: () => files.remove() }));
      wrap.appendChild(files);
    }
    if (Array.isArray(opts.images)) {
      opts.images.forEach((img) => {
        if (img && img.data) {
          const mime = img.mime || "image/png";
          wrap.appendChild(
            mk("img", {
              class: "w2-ai-qr", "data-private-result": "1",
              src: "data:" + mime + ";base64," + img.data,
              alt: "QR",
            })
          );
        }
      });
    }

    if (opts.confirm_card && opts.confirm_card.cid) {
      const card = opts.confirm_card;
      const cleanToolName = humanizeTraceLabel({ label: card.summary || card.tool || "" });
      const cardEl = mk("div", { class: "w2-ai-confirm" });
      cardEl.appendChild(mk("div", { class: "w2-ai-confirm__title", text: "⚠ " + tr("aip.confirmTitle") }));
      cardEl.appendChild(mk("div", { text: card.summary || tr("aip.confirmDesc", { tool: cleanToolName }) }));

      const okBtn = mk("button", { type: "button", class: "w2-ai-cbtn w2-ai-cbtn--ok", text: tr(card.once ? "aip.once" : "aip.confirmOk") });
      const always = card.can_remember ? mk("button", {type:"button", class:"w2-ai-cbtn", text:tr("aip.always")}) : null;
      const noBtn = mk("button", { type: "button", class: "w2-ai-cbtn", text: "✖ " + tr("aip.confirmCancel") });

      const phrase = typeof card.phrase === "string" ? card.phrase : "";
      const consent = mk("input", { type: "text", class: "gx-input", autocomplete: "off", spellcheck: "false" });
      if (card.block) cardEl.appendChild(mk("div", { class: "w2-ai-confirm__code", text: card.block }));
      if (phrase) {
        okBtn.disabled = true;
        cardEl.appendChild(mk("label", {}, [tr("aip.typePhrase"), mk("strong", { text: phrase }), consent]));
        consent.addEventListener("input", () => { okBtn.disabled = consent.value !== phrase; });
      }
      const resolveIt = async (approve, remember = false) => {
        if (approve && phrase && consent.value !== phrase) return;
        const session = STATE.session;
        if (remember && !(await window.KaskadPanel.confirmDialog({
          title:tr("aip.always"), text:card.summary + "\n\n" + tr("aip.repeat"), okLabel:tr("aip.always"),
        }))) return;
        if (session !== STATE.session || !isAuthenticatedPanel() || !STATE.open || !cardEl.isConnected || noBtn.disabled) return;
        if (always) always.disabled = true;
        consent.disabled = true;
        okBtn.disabled = true;
        noBtn.disabled = true;
        okBtn.textContent = tr("aip.confirmBusy");
        const follow = DOM.msgs.scrollHeight-DOM.msgs.scrollTop-DOM.msgs.clientHeight<48;
        wrap.querySelector(".w2-ai-outcome")?.remove();
        const status = approve ? runningStatus(cardEl.appendChild(mk("div",{class:"w2-ai-busy"}))) : null;
        if (follow) DOM.msgs.scrollTop=DOM.msgs.scrollHeight;
        const res = await chatRequest(cardEl, body => apiJson("POST", "/api/gw/ai/confirm", body), {
          cid: card.cid,
          approve: approve,
          remember,
          phrase: approve && phrase ? consent.value : undefined,
          lang: detectLang(),
        }, approve, status?.update).catch(()=>({ok:false,error:tr("aip.lostReply")}));
        status?.end();
        if (session !== STATE.session || !isAuthenticatedPanel() || !cardEl.isConnected) return;
        cardEl.remove();
        appendMessageBubble({
          deliveries: res.deliveries || [],
          role: "ai",
          outcome: status && res.ok ? tr("aip.done")+" · "+status.elapsed() : undefined,
          text: res.reply || res.error || "",
          trace: res.trace || [],
          images: res.images || [],
        });
      };
      okBtn.addEventListener("click", () => resolveIt(true));
      noBtn.addEventListener("click", () => resolveIt(false));
      if (always) always.addEventListener("click", () => resolveIt(true, true));
      cardEl.appendChild(mk("div", { class: "w2-ai-confirm__btns" }, [okBtn, noBtn, always]));
      wrap.appendChild(cardEl);
    }

    if (opts.unconfigured) {
      const cfgBtn = mk("button", {
        type: "button",
        class: "w2-ai-cbtn w2-ai-cbtn--ok",
        text: tr("aip.openSettings"),
        onclick: openAiSettings,
      });
      const box = mk("div", { class: "w2-ai-confirm" }, [cfgBtn]);
      wrap.appendChild(box);
    }

    if (role === "ai" && opts.readonlyNote) {
      wrap.appendChild(mk("div", { class: "w2-ai-msg__ro", text: tr("aip.roNote") }));
    }

    if (suggested.length) {
      const follow = mk("div", {class:"w2-ai-next"}, [mk("small",{text:tr("aip.cmdNext")})]);
      for (const c of suggested) {
        const button = mk("button",{type:"button",class:"w2-ai-cbtn",title:c.text,
          onclick:()=>c.id==="swap" ? sendPrompt(c.text) : DOM.commands.choose(c)},
          [mk("span",{text:c.id==="swap" ? c.label : "/"+c.id+" · "+c.label})]);
        if (c === suggested[0]) button.appendChild(mk("kbd",{text:"Caps Lock",title:tr("aip.cmdCaps")}));
        follow.appendChild(button);
      }
      wrap.appendChild(follow);
    }
    if (replace) replace.replaceWith(wrap);
    else DOM.msgs.appendChild(wrap);
    if (replace && wrap !== DOM.msgs.lastElementChild) return wrap;
    STATE.suggested = suggested;
    if (!STATE.open) STATE.scrollOnOpen=true;
    DOM.msgs.scrollTop = DOM.msgs.scrollHeight;
    if (opts.outcome && wrap.offsetHeight > DOM.msgs.clientHeight - 32) {
      DOM.msgs.scrollTop += wrap.getBoundingClientRect().top - DOM.msgs.getBoundingClientRect().top - 12;
    }
    return wrap;
  }

  function renderInitialHistory(st) {
    if (!DOM) return;
    DOM.msgs.replaceChildren();
    const hist = st && Array.isArray(st.history) ? st.history : [];
    const isHelper = st && st.config && st.config.mode === "helper";
    if (hist.length > 0) {
      hist.forEach((m) => {
        if (m.role !== "user" && m.role !== "assistant") return;
        appendMessageBubble({
          role: m.role === "user" ? "user" : "ai",
          source: m.source || "text",
          text: m.content || m.text || "",
          trace: m.role === "assistant" ? (m.actions || []) : [],
          readonlyNote: m.role === "assistant" && isHelper,
        });
      });
      return;
    }
    if (st && !st.configured) {
      appendMessageBubble({ role: "ai", text: tr("aip.unconfCard"), unconfigured: true });
    } else {
      showQuick(true);
    }
  }

  async function refreshStatus(forceHistory) {
    if (!isAuthenticatedPanel()) return null;
    const session = STATE.session;
    const res = await apiJson("GET", "/api/gw/ai/status?lang=" + encodeURIComponent(detectLang()));
    if (session !== STATE.session || !isAuthenticatedPanel()) return null;
    if (res && res.ok) {
      STATE.status = res;
      updateHeaderFromStatus();
      if (!STATE.busy && (forceHistory || (!STATE.loadedOnce && !DOM.msgs.childElementCount))) {
        STATE.loadedOnce = true;
        renderInitialHistory(res);
      }
    }
    return res;
  }

  function runningStatus(bar=DOM.busy, onStopped) {
    const session = STATE.session, start = Date.now();
    const phase = mk("span",{class:"w2-ai-phase",role:"status"});
    const clock = mk("span",{class:"w2-ai-elapsed",role:"timer"});
    const stop = mk("button",{type:"button",class:"w2-ai-stop",text:tr("aip.stop"),hidden:true});
    const labels = {model:"aip.phaseModel",checking:"aip.phaseCheck",tool:"aip.phaseTool",
      analyzing:"aip.phaseAnalysis",summary:"aip.phaseSummary",stopping:"aip.stopping"};
    let timer, id="", key=labels.model, last=start, stopping=false, failed=false;
    let accepted=false, checkingEnd=false, nextCheck=0;
    const active = () => session===STATE.session && phase.parentNode===bar && bar.isConnected && isAuthenticatedPanel();
    const elapsed = () => {
      const sec = Math.floor((Date.now()-start)/1000);
      return Math.floor(sec/60)+":"+String(sec%60).padStart(2,"0");
    };
    const draw = () => {
      const label = checkingEnd ? "aip.stopPending" : stopping ? labels.stopping : failed ? "aip.stopError" :
        Date.now()-last>10000 ? "aip.phaseFail" :
        key===labels.model && Date.now()-start>=8000 ? "aip.phaseWait" : key;
      if (phase.textContent!==tr(label)) phase.textContent=tr(label);
      stop.disabled=stopping;
      stop.hidden=!id;
    };
    const tick = () => {
      if (!active()) return;
      draw();
      clock.textContent=elapsed();
      timer=setTimeout(tick,1000);
    };
    stop.addEventListener("click",async ()=>{
      if (!active() || !id || stopping) return;
      stopping=true;
      draw();
      const res=await apiJson("POST","/api/gw/ai/activity",{action:"stop",id}).catch(()=>null);
      if (!active()) return;
      if (res?.ok) { accepted=true; return; }
      stopping=false;
      failed=true;
      draw();
    });
    bar.replaceChildren(mk("span",{class:"w2-ai-spinner","aria-hidden":"true"}),phase,clock,stop);
    bar.hidden=false;
    tick();
    return {
      async update(doc) {
        if (active() && accepted && !doc.run_id) {
          checkingEnd=true;
          draw();
          // The watch can also disappear when its start event ages out of the journal.
          // Release only on a matching terminal event, keeping the original POST alive.
          if (!onStopped || Date.now()<nextCheck) return;
          nextCheck=Date.now()+2500;
          const activity=await apiJson("GET","/api/gw/ai/activity?lang="+detectLang());
          if (active() && activity?.ok && Array.isArray(activity.runs) && !activity.runs.some(r=>r.id===id) &&
              activity.events?.some(e=>e.run===id && e.channel==="web" && e.state==="stopped")) {
            onStopped();
            return true;
          }
          return;
        }
        if (!active() || !/^[a-f0-9]{24}$/.test(doc.run_id || "") || (id && id!==doc.run_id)) return;
        checkingEnd=false;
        id=doc.run_id;
        last=Date.now();
        key=labels[doc.phase] || labels.model;
        if (doc.phase==="stopping") stopping=true;
        draw();
      },
      elapsed,
      end() {
        clearTimeout(timer);
        if (!active()) return;
        bar.hidden=true;
        bar.replaceChildren();
      }
    };
  }

  // Keep per-request progress separate even when another tab or Telegram is working.
  // Render public action descriptions and trusted terminal frames only.
  async function chatRequest(parent, submit, body, watch=true, onStatus) {
    if (!watch || !window.crypto?.getRandomValues || !parent) return submit(body);
    const ref = Array.from(window.crypto.getRandomValues(new Uint8Array(16)), v=>v.toString(16).padStart(2,"0")).join("");
    const session = STATE.session;
    const stage = mk("div",{class:"w2-ai-progress",hidden:true});
    const reason = mk("div",{role:"status"});
    const notes = mk("div");
    const commands = mk("pre",{class:"w2-ai-live-lines",hidden:true,tabindex:"0"});
    const open = mk("button",{type:"button",class:"w2-ai-cbtn",text:tr("aip.terminal"),onclick:openTerminal});
    // Keep the confirmation's stop button below the output even on short screens.
    const bar = parent.querySelector(".w2-ai-busy");
    if (bar) stage.appendChild(open);
    stage.appendChild(notes);
    stage.appendChild(reason);
    stage.appendChild(commands);
    if (!bar) stage.appendChild(open);
    parent.insertBefore(stage,bar);
    let done = false, timer, previous="";
    const alive = ()=>!done && session===STATE.session && parent.isConnected && isAuthenticatedPanel();
    const poll = async ()=>{
      if (!alive()) return;
      try {
        if (!STATE.open || document.hidden) return;
        const doc = await apiJson("GET","/api/gw/ai/activity?watch="+ref+"&lang="+detectLang());
        if (!alive() || !doc?.ok) return;
        if (onStatus && await onStatus(doc)) { done=true; return; }
        if (!alive()) return;
        const lines=[];
        let lastCommand=-1;
        for (const tail of doc.terminal || []) {
          lastCommand=-1;
          for (const l of tail.lines || []) {
            if (l.kind==="ssh" || l.kind==="command") lastCommand=lines.length;
            if (l.kind==="ssh") lines.push("$ ssh kaskad@"+tail.target+" "+l.text);
            if (l.kind==="command") lines.push("$ "+l.text);
            if (["stdout","output","error","exit"].includes(l.kind)) lines.push(l.text);
          }
        }
        const why=doc.steps?.at(-1) || "";
        let shown=lines.slice(-10).join("\n").slice(-1700);
        if (lastCommand>=0 && (lines.length-lastCommand>7 || lines.slice(lastCommand).join("\n").length>1700)) {
          const command=lines[lastCommand].slice(0,500);
          const output=lines.slice(lastCommand+1).slice(-6).join("\n").slice(-(1699-command.length));
          shown=command+(output ? "\n"+output : "");
        }
        const key=JSON.stringify([doc.briefs,why,shown]);
        if ((!shown && !why && !doc.briefs?.length) || previous===key) return;
        previous=key;
        const follow=DOM.msgs.scrollHeight-DOM.msgs.scrollTop-DOM.msgs.clientHeight<48;
        const followCode=commands.scrollHeight-commands.scrollTop-commands.clientHeight<26;
        stage.hidden=false;
        const initial=parent.querySelector(".w2-ai-msg__text");
        if (onStatus && initial) initial.hidden=true;
        if (doc.briefs?.length && notes.dataset.count!==String(doc.briefs.length)) {
          const block=briefList(doc.briefs,notes.firstElementChild?.open!==false);
          if (block) notes.replaceChildren(block);
          notes.dataset.count=String(doc.briefs.length);
        }
        reason.textContent=why;
        commands.hidden=open.hidden=!shown;
        commands.textContent=shown;
        if (followCode) commands.scrollTop=commands.scrollHeight;
        if (follow) DOM.msgs.scrollTop=DOM.msgs.scrollHeight;
      } catch (_) {
        // Status polling never retries the user's POST.
      } finally {
        if (alive()) timer=setTimeout(poll,document.hidden || !STATE.open ? 1800 : 450);
      }
    };
    timer=setTimeout(poll,180);
    try {
      return await submit({...body,watch:ref});
    } finally {
      done=true;
      clearTimeout(timer);
      stage.remove();
    }
  }

  async function sendPrompt(rawText, source) {
    if (!DOM || STATE.busy || dictation || !isAuthenticatedPanel()) return;
    const text = String(rawText === undefined ? DOM.input.value : rawText).trim();
    if (rawText === undefined && text.startsWith("/")) {
      const id = text.slice(1).split(/\s/)[0].toLowerCase();
      if (id === "terminal" && !/\s/.test(text)) {
        DOM.commands.hide();
        DOM.input.value = "";
        STATE.pendingVoiceFlag = false;
        resizeInput();
        openTerminal();
        return;
      }
      if (id !== "ssh") {
        if (commandKnown(id) && id !== "terminal" && !(id==="k3" && /\s/.test(text))) DOM.commands.choose(draftCommand(id));
        else DOM.commands.show(true);
        return;
      }
    }
    if (!text) return;
    DOM.commands.hide();
    const src = source || (STATE.pendingVoiceFlag ? "voice" : "text");
    if (!isMobileViewport() && DOM.dock.contains(document.activeElement)) DOM.input.focus();
    if (rawText === undefined) {
      STATE.pendingVoiceFlag = false;
      DOM.input.value = "";
      resizeInput();
    }

    appendMessageBubble({ role: "user", text: text === "/ssh" ? tr("aip.ssh") : text, source: src });
    const thinking = appendMessageBubble({ role: "ai", text: tr("aip.thinking") });

    const session = STATE.session;
    STATE.busy = true;
    DOM.sendBtn.disabled = true;
    let detached=false;
    const status=runningStatus(DOM.busy, ()=>{
      detached=true;
      status.end();
      thinking.replaceChildren(mk("div",{class:"w2-ai-msg__text",role:"status",text:tr("aip.awaitReply")}));
      STATE.busy=false;
      DOM.sendBtn.disabled=false;
    });
    DOM.msgs.scrollTop=DOM.msgs.scrollHeight;
    try {
      const res = await chatRequest(thinking, body => apiJson("POST", "/api/gw/ai/chat", body), {
        text: text,
        message: text,
        source: src,
        voice_draft: src === "voice",
        lang: detectLang(),
        context: currentPageContext(),
      }, true, status.update).catch(()=>({ok:false,error:tr("aip.errNet")}));
      if (session !== STATE.session || !isAuthenticatedPanel() || (detached && !thinking.isConnected)) return;
      status.end();
      if (!detached) thinking.remove();
      const replace = detached ? thinking : null;
      if (res && res.ok) {
        const effMode = res.mode || currentActiveMode();
        if (!detached) {
          if (res.mode && DOM.modeSel) DOM.modeSel.value = res.mode;
          showModeAccess(effMode);
        }
        appendMessageBubble({
          role: "ai",
          text: res.reply || (res.ssh_targets || res.confirm_card || res.pending_confirm ? "" : tr("aip.noAnswer")),
          outcome: tr(res.confirm_card || res.pending_confirm ? "aip.confirmWait" :
            res.partial || (!res.reply && !res.ssh_targets) ? "aip.partial" : "aip.done")+" · "+status.elapsed(),
          briefs: res.briefs,
          trace: res.trace || res.tool_calls || [],
          tabs: res.browser_tabs,
          sshTargets: res.ssh_targets,
          steps: res.ssh_target ? [] : res.next_steps,
          swap: res.swap_offer,
          swaps: res.swap_offers,
          sshTarget: res.ssh_target,
          canReplaceIp: res.can_replace_ip,
          exitTask: res.exit_task,
          confirm_card: res.confirm_card || res.pending_confirm || null,
          images: res.images || [],
          readonlyNote: effMode === "helper",
        }, replace);
      } else {
        appendMessageBubble({
          role: "ai",
          text: (res && res.error) || tr("aip.errNet"),
          unconfigured: Boolean(res && res.unconfigured),
        }, replace);
      }
      window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
    } finally {
      status.end();
      if (session === STATE.session && !detached) {
        STATE.busy = false;
        DOM.sendBtn.disabled = false;
      }
    }
  }

  // Audio capture and draft reconciliation are shared with the Telegram Mini App.
  let dictation = null;

  function resizeInput() {
    const box = DOM.input;
    box.rows = 1;
    if (box.value) {
      const css = window.getComputedStyle?.(box);
      const padding = css ? parseFloat(css.paddingTop) + parseFloat(css.paddingBottom) : 16;
      box.rows = Math.min(5, Math.max(1, Math.ceil((box.scrollHeight - padding) / 18)));
    }
  }

  async function transcribeDraft(blob, signal) {
    const url = resolveApiUrl("api/gw/ai/transcribe?draft=1&lang=" + encodeURIComponent(detectLang()));
    const resp = await fetch(url, {
      method:"POST", credentials:"same-origin", redirect:"error", cache:"no-store", signal,
      headers:{"Content-Type":blob.type, "X-Kaskad-Admin":"1"}, body:blob
    });
    const data = await resp.json();
    if (!resp.ok || !data?.ok) throw Object.assign(Error(data?.error || tr("aip.errNet")), {status:resp.status});
    return data.text;
  }

  async function toggleMic() {
    if (dictation) return dictation.stop();
    if (!DOM || !STATE.open || STATE.busy || !isAuthenticatedPanel()) return;
    if (!window.KaskadDictation) return appendMessageBubble({role:"ai", text:tr("aip.micUnsupported")});
    const wasVoice = STATE.pendingVoiceFlag;
    const status = mk("span", {text:tr("aip.micStarting")});
    const cancel = mk("button", {type:"button", id:"aiMicCancel", text:tr("aip.micDiscard"),
      onclick:() => draft.cancel(true)});
    const draft = window.KaskadDictation({
      field:DOM.input, lang:detectLang(), transcribe:transcribeDraft,
      browserConsent:tr("aip.micConsent"),
      onText() {
        STATE.pendingVoiceFlag = true;
        resizeInput();
      },
      onStatus(mode, sec) {
        const recording = mode !== "finishing";
        DOM.micBtn.disabled = !recording;
        if (DOM.micBtn.classList.contains("is-recording") !== recording) {
          DOM.micBtn.classList.toggle("is-recording", recording);
          DOM.micBtn.replaceChildren(svgIcon(recording ? "stop" : "mic"));
        }
        DOM.micBtn.title = tr(recording ? "aip.micStop" : "aip.micBusy");
        DOM.micBtn.setAttribute("aria-label", DOM.micBtn.title);
        DOM.micBtn.setAttribute("aria-pressed", String(recording));
        status.textContent = tr(!recording ? "aip.micBusy" : mode === "after" ? "aip.micAfter" :
          mode === "browser" ? "aip.micBrowser" : "aip.micRec", {sec});
      },
      onEnd(reason, message, discard) {
        dictation = null;
        if (discard) STATE.pendingVoiceFlag = wasVoice && !!DOM.input.value.trim();
        DOM.micBtn.classList.remove("is-recording");
        DOM.micBtn.replaceChildren(svgIcon("mic"));
        DOM.micBtn.disabled = false;
        DOM.micBtn.title = tr("aip.mic");
        DOM.micBtn.setAttribute("aria-label", DOM.micBtn.title);
        DOM.micBtn.setAttribute("aria-pressed", "false");
        DOM.sendBtn.disabled = STATE.busy;
        DOM.micStatus.hidden = true;
        DOM.micStatus.replaceChildren();
        resizeInput();
        if (reason) {
          const errors = {limit:"aip.micLimit", denied:"aip.micDenied", unsupported:"aip.micUnsupported",
            empty:"aip.micEmpty", full:"aip.micFull"};
          appendMessageBubble({role:"ai", text:message || tr(errors[reason] || "aip.errNet")});
        }
      }
    });
    dictation = draft;
    DOM.commands.hide();
    DOM.sendBtn.disabled = DOM.micBtn.disabled = true;
    DOM.micStatus.hidden = false;
    DOM.micStatus.replaceChildren(status, cancel);
    if (!STATE.status) await refreshStatus(false);
    if (dictation === draft) draft.start(STATE.status?.voice);
  }

  /* ── Live Drag Splitter & Floating Drag/Resize (Pure CSSOM stylesheet rule, 0 DOM [style] attributes) ── */
  function attachSplitterEvents(splitter) {
    let dragging = false;
    splitter.addEventListener("pointerdown", (ev) => {
      if (isMobileViewport() || !STATE.open || STATE.placement === "float") return;
      dragging = true;
      splitter.classList.add("is-dragging");
      try {
        splitter.setPointerCapture(ev.pointerId);
      } catch (_e) {
        /* ignore */
      }
      ev.preventDefault();
    });

    splitter.addEventListener("pointermove", (ev) => {
      if (!dragging || !DOM || typeof DOM.work.getBoundingClientRect !== "function") return;
      const rect = DOM.work.getBoundingClientRect();
      if (STATE.placement === "right") {
        const w = Math.round(Math.max(290, Math.min(window.innerWidth * 0.55, rect.right - ev.clientX)));
        setDockCssVar("--ai-dock-w", w + "px");
        savePref(STORAGE_W_KEY, w);
      } else if (STATE.placement === "left") {
        const w = Math.round(Math.max(290, Math.min(window.innerWidth * 0.55, ev.clientX - rect.left)));
        setDockCssVar("--ai-dock-w", w + "px");
        savePref(STORAGE_W_KEY, w);
      } else if (STATE.placement === "bottom") {
        const h = Math.round(Math.max(195, Math.min(window.innerHeight * 0.58, rect.bottom - ev.clientY)));
        setDockCssVar("--ai-dock-h", h + "px");
        savePref(STORAGE_H_KEY, h);
      }
    });

    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      splitter.classList.remove("is-dragging");
    };
    splitter.addEventListener("pointerup", endDrag);
    splitter.addEventListener("pointercancel", endDrag);
  }

  function attachFloatDragEvents(headBar, dockEl, floatGrip) {
    let moving = false;
    let startX = 0;
    let startY = 0;
    let origLeft = 0;
    let origTop = 0;
    let boxW = 396;
    let boxH = 540;

    headBar.addEventListener("pointerdown", (ev) => {
      if (isMobileViewport() || !STATE.open || STATE.placement !== "float") return;
      const t = ev.target;
      if (t && typeof t.closest === "function" && t.closest("button, select, input, textarea, a, .w2-ai-menu")) {
        return;
      }
      if (typeof dockEl.getBoundingClientRect !== "function") return;
      const r = dockEl.getBoundingClientRect();
      moving = true;
      startX = ev.clientX;
      startY = ev.clientY;
      origLeft = r.left;
      origTop = r.top;
      boxW = r.width || 396;
      boxH = r.height || 540;
      dockEl.classList.add("is-dragging-float");
      try {
        headBar.setPointerCapture(ev.pointerId);
      } catch (_e) { /* ignore */ }
      ev.preventDefault();
    });

    headBar.addEventListener("pointermove", (ev) => {
      if (!moving) return;
      const maxX = Math.max(8, (window.innerWidth || 1440) - boxW - 8);
      const maxY = Math.max(8, (window.innerHeight || 900) - boxH - 8);
      const nextX = Math.round(Math.max(8, Math.min(maxX, origLeft + (ev.clientX - startX))));
      const nextY = Math.round(Math.max(8, Math.min(maxY, origTop + (ev.clientY - startY))));
      STATE.floatCustomPos = true;
      dockEl.setAttribute("data-float-pos", "custom");
      setDockCssVar("--ai-float-x", nextX + "px");
      setDockCssVar("--ai-float-y", nextY + "px");
      savePref(STORAGE_FX_KEY, nextX);
      savePref(STORAGE_FY_KEY, nextY);
    });

    const stopMove = () => {
      if (!moving) return;
      moving = false;
      dockEl.classList.remove("is-dragging-float");
    };
    headBar.addEventListener("pointerup", stopMove);
    headBar.addEventListener("pointercancel", stopMove);

    if (floatGrip) {
      let resizing = false;
      let rsX = 0;
      let rsY = 0;
      let startW = 396;
      let startH = 540;
      floatGrip.addEventListener("pointerdown", (ev) => {
        if (isMobileViewport() || !STATE.open || STATE.placement !== "float") return;
        if (typeof dockEl.getBoundingClientRect !== "function") return;
        const r = dockEl.getBoundingClientRect();
        resizing = true;
        rsX = ev.clientX;
        rsY = ev.clientY;
        startW = r.width || 396;
        startH = r.height || 540;
        if (!STATE.floatCustomPos) {
          STATE.floatCustomPos = true;
          dockEl.setAttribute("data-float-pos", "custom");
          setDockCssVar("--ai-float-x", Math.max(8, Math.round(r.left)) + "px");
          setDockCssVar("--ai-float-y", Math.max(8, Math.round(r.top)) + "px");
        }
        try {
          floatGrip.setPointerCapture(ev.pointerId);
        } catch (_e) { /* ignore */ }
        ev.preventDefault();
        ev.stopPropagation();
      });
      floatGrip.addEventListener("pointermove", (ev) => {
        if (!resizing) return;
        const r = typeof dockEl.getBoundingClientRect === "function" ? dockEl.getBoundingClientRect() : { left: 24, top: 72 };
        const maxW = Math.max(300, (window.innerWidth || 1440) - r.left - 8);
        const maxH = Math.max(300, (window.innerHeight || 900) - r.top - 8);
        const nextW = Math.round(Math.max(300, Math.min(maxW, startW + (ev.clientX - rsX))));
        const nextH = Math.round(Math.max(300, Math.min(maxH, startH + (ev.clientY - rsY))));
        setDockCssVar("--ai-float-w", nextW + "px");
        setDockCssVar("--ai-float-h", nextH + "px");
        savePref(STORAGE_FW_KEY, nextW);
        savePref(STORAGE_FH_KEY, nextH);
      });
      const stopResize = () => {
        resizing = false;
      };
      floatGrip.addEventListener("pointerup", stopResize);
      floatGrip.addEventListener("pointercancel", stopResize);
    }
  }

  function ensureTriggerMounted() {
    if (!DOM || !DOM.trigBtn) return;
    DOM.trigBtn.hidden = !isAuthenticatedPanel();
    const head = document.getElementById("head");
    if (!head) return;

    const srvLine = head.querySelector("#srvLine");
    if (srvLine) {
      if (!srvLine.contains(DOM.trigBtn)) srvLine.appendChild(DOM.trigBtn);
      return;
    }
    if (head.contains(DOM.trigBtn)) return;

    const refresh = document.getElementById("refreshBtn");
    if (refresh && refresh.parentNode === head) {
      head.insertBefore(DOM.trigBtn, refresh);
      return;
    }
    const phoneRow = head.querySelector(".kk-mhead__row");
    if (phoneRow) {
      phoneRow.appendChild(DOM.trigBtn);
      return;
    }
    head.appendChild(DOM.trigBtn);
  }

  function onRouteMaybeChanged() {
    if (!DOM) return;
    DOM.commands.hide();
    const nextKey = detectActiveRoute().key;
    if (nextKey !== STATE.activeRouteKey || STATE.open) {
      renderChips(buildContextChips());
    }
  }

  function mountDom() {
    if (DOM) return DOM;
    const main = document.getElementById("main") || document.querySelector(".kk-main");
    if (!main || !main.parentNode) return null;

    readSavedPrefs();

    const trigDot = mk("span", { class: "w2-ai-trig__dot", "aria-hidden": "true" });
    const trigBtn = mk(
      "button",
      {
        type: "button",
        id: "aiToggleBtn",
        class: "w2-ai-trig",
        title: tr("aip.trigTitle"),
        "aria-label": tr("aip.trigTitle"),
        "aria-expanded": "false",
        hidden: !isAuthenticatedPanel(),
        onclick: () => toggle(),
      },
      [mk("span", { class: "w2-ai-trig__ic" }, [svgIcon("sparkle")]), mk("span", { text: tr("aip.trig") }), trigDot]
    );

    const modeSel = mk(
      "select",
      {
        class: "w2-ai-mode-sel",
        "aria-label": tr("aip.modeLabel"),
        onchange: async () => {
          const nextMode = modeSel.value;
          const previous = (STATE.status && STATE.status.config && STATE.status.config.mode) || "operator";
          modeSel.value = previous;
          if (nextMode === previous || modeSel.disabled) return;
          modeSel.disabled = true;
          try {
            if (nextMode === "autopilot" && !(await window.KaskadPanel.confirmDialog({
              title: tr("aip.mode.autoTitle"), text: tr("aip.mode.confirmAuto"), okLabel: tr("aip.mode.enableAuto"),
            }))) return;
            const result = await apiJson("PUT", "/api/gw/ai/config", { mode: nextMode });
            if (!result.ok) {
              const message = result.error || tr("aip.errNet");
              if (window.KaskadPanel && window.KaskadPanel.toast) window.KaskadPanel.toast(message, "", "danger");
              else appendMessageBubble({ role: "ai", text: message });
              return;
            }
            await refreshStatus(false);
            window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
          } finally {
            modeSel.disabled = false;
          }
        },
      },
      [
        mk("option", { value: "helper", text: tr("aip.mode.helper") }),
        mk("option", { value: "operator", text: tr("aip.mode.operator") }),
        mk("option", { value: "autopilot", text: tr("aip.mode.autopilot") }),
      ]
    );
    modeSel.value = "operator";

    const subLine = mk("div", { class: "w2-ai-head__sub", text: tr("aip.sub.unconf") });

    const menuItems = {};
    const menuIcons = { right: "⇥", left: "⇤", bottom: "⤓", float: "⧉" };
    const menu = mk("div", { id: "aiDockMenu", class: "w2-ai-menu", role: "menu", hidden: true });
    PLACEMENTS.forEach((mode) => {
      const btn = mk(
        "button",
        {
          type: "button",
          class: "w2-ai-menu__item",
          role: "menuitem",
          "data-place": mode,
          onclick: () => setPlacement(mode),
        },
        [mk("span", { text: tr(PLACE_LABEL_KEY[mode]) }), mk("span", { text: menuIcons[mode], "aria-hidden": "true" })]
      );
      menuItems[mode] = btn;
      menu.appendChild(btn);
    });

    const menuBtn = mk(
      "button",
      {
        type: "button",
        id: "aiDockMenuBtn",
        class: "w2-ai-ibtn",
        title: tr("aip.place.btn"),
        "aria-label": tr("aip.place.btn"),
        "aria-haspopup": "menu",
        "aria-expanded": "false",
        onclick: toggleMenu,
      },
      [svgIcon("dock")]
    );

    const placeWrap = mk("div", { class: "w2-ai-place-wrap" }, [menuBtn, menu]);
    const gearBtn = mk(
      "button",
      {
        type: "button",
        class: "w2-ai-ibtn",
        title: tr("aip.settings"),
        "aria-label": tr("aip.settings"),
        onclick: openAiSettings,
      },
      [svgIcon("gear")]
    );
    const closeBtn = mk(
      "button",
      {
        type: "button",
        id: "aiCloseBtn",
        class: "w2-ai-ibtn",
        title: tr("aip.close"),
        "aria-label": tr("aip.close"),
        onclick: () => close(),
      },
      [svgIcon("close")]
    );

    const sheetGrab = mk("button", {
      type: "button",
      id: "aiSheetGrab",
      class: "w2-ai-grab",
      title: tr("aip.sheetToggle"),
      "aria-label": tr("aip.sheetToggle"),
      onclick: () => {
        STATE.sheet = STATE.sheet === "full" ? "half" : "full";
        applyLayoutState();
      },
    });

    const quick = mk("button", {type:"button", class:"w2-ai-quick", title:tr("aip.quick"),
      "aria-expanded":"false", "aria-controls":"aiWelcome", onclick:()=> {
        if (DOM.msgs.childElementCount) showQuick(DOM.welcome.hidden);
        else DOM.input.focus();
      }}, [svgIcon("chat"),mk("span",{text:tr("aip.title")}),svgIcon("down")]);
    const shell = mk("button", {type:"button", class:"w2-ai-ibtn", title:tr("aip.terminal"),
      "aria-label":tr("aip.terminal"), onclick:openTerminal}, [svgIcon("shell")]);
    const headBar = mk("div", { class: "w2-ai-head" }, [quick,
      mk("div", { class: "w2-ai-head__acts" }, [window.KaskadPanel?.apeButton?.("assistant"), shell, placeWrap, gearBtn, closeBtn]),
    ]);
    const back = mk("button", {type:"button",class:"w2-ai-cbtn w2-ai-back",hidden:true,onclick:()=>{
      if (!isAuthenticatedPanel()) return;
      STATE.nodeReturn = "";
      close();
      window.KaskadPanel.openNodeAdd({ existing: true });
    }});
    const chips = mk("div", { id: "aiChips", class: "w2-ai-chips" });
    const welcome = mk("div", {class:"w2-ai-welcome",id:"aiWelcome",hidden:true},[
      mk("section",{},[mk("span",{class:"w2-ai-star","aria-hidden":"true"}),mk("h2",{text:tr("aip.greeting")}),
        mk("p",{text:tr("aip.welcome")}),chips]),
    ]);
    const roBar = mk("div", { id: "aiReadonlyBar", class: "w2-ai-ro-bar" }, [
      mk("span", {text:tr("aip.operatorBanner")}),
    ]);
    const msgs = mk("div", { id: "aiMsgs", class: "w2-ai-msgs", role: "log", "aria-live": "polite" });

    const input = mk("textarea", {
      id: "aiInput",
      class: "w2-ai-input",
      rows: "1",
      placeholder: tr("aip.inputPh"),
      "aria-label": tr("aip.inputPh"),
    });
    input.addEventListener("input", () => {
      if (!input.value.trim()) STATE.pendingVoiceFlag = false;
      resizeInput();
    });
    const commands = commandMenu(input);
    // macOS can report the second toggle as keyup only. Never apply twice on a key pair.
    let capsPressed = false;
    input.addEventListener("blur", () => { capsPressed = false; });
    input.addEventListener("keyup", ev => {
      if (ev.key !== "CapsLock") return;
      if (!capsPressed) commands.press(ev);
      capsPressed = false;
    });
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "CapsLock") capsPressed = true;
      if (commands.press(ev)) return;
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
        if (ev.repeat) { ev.preventDefault(); return; }
        ev.preventDefault();
        sendPrompt();
      }
    });

    const micBtn = mk(
      "button",
      {
        type: "button",
        id: "aiMicBtn",
        class: "w2-ai-mic",
        title: tr("aip.mic"),
        "aria-label": tr("aip.mic"),
        onclick: toggleMic,
      },
      [svgIcon("mic")]
    );

    const sendBtn = mk(
      "button",
      {
        type: "button",
        id: "aiSendBtn",
        class: "w2-ai-send",
        title: tr("aip.send"),
        "aria-label": tr("aip.send"),
        onclick: () => sendPrompt(),
      },
      [svgIcon("send")]
    );

    const micStatus = mk("div", { class: "w2-ai-mic-status", hidden: true });
    const modelName = mk("span",{text:"K3"});
    const modelBtn = mk("button",{type:"button",class:"w2-ai-model","aria-describedby":"aiModelInfo",
      onclick:openAiSettings},[mk("span",{class:"w2-ai-star","aria-hidden":"true"}),modelName]);
    subLine.id="aiModelInfo";
    const modeBox = mk("div",{class:"w2-ai-mode"},[svgIcon("shield"),modeSel,svgIcon("down")]);
    const busy = mk("div", { id:"aiBusy", class:"w2-ai-busy", hidden:true });
    const foot = mk("div", { class: "w2-ai-foot" }, [commands.panel, input,
      mk("div",{class:"w2-ai-controls"},[commands.toggle,modelBtn,modeBox,micBtn,sendBtn]),subLine]);
    const floatGrip = mk("div", {
      class: "w2-ai-float-grip",
      title: tr("aip.floatGrip"),
      "aria-label": tr("aip.floatGrip"),
    });

    const dock = mk("aside", { id: "aiDock", class: "w2-ai-dock", "aria-label": tr("aip.title"), hidden: true }, [
      sheetGrab,
      headBar,
      back,
      roBar,
      welcome,
      msgs,
      busy,
      micStatus,
      foot,
      floatGrip,
    ]);
    attachFloatDragEvents(headBar, dock, floatGrip);

    const splitter = mk("div", {
      id: "aiSplitter",
      class: "w2-ai-splitter",
      role: "separator",
      "aria-label": tr("aip.splitter"),
      hidden: true,
    });
    attachSplitterEvents(splitter);

    const work = mk("div", { id: "aiWork", class: "w2-ai-work", "data-dock": "closed" });
    main.parentNode.insertBefore(work, main);
    work.appendChild(main);
    work.appendChild(splitter);
    work.appendChild(dock);

    DOM = {
      work,
      dock,
      splitter,
      trigBtn,
      trigDot,
      modeSel,
      subLine,
      menuBtn,
      menu,
      menuItems,
      back, welcome, quick, modelBtn, modelName,
      chips,
      roBar,
      msgs,
      busy,
      commands,
      input,
      micBtn,
      micStatus,
      sendBtn,
    };

    renderChips(buildContextChips());
    ensureTriggerMounted();
    if (typeof MutationObserver === "function") {
      const headEl = document.getElementById("head");
      if (headEl) {
        const obs = new MutationObserver(() => ensureTriggerMounted());
        obs.observe(headEl, { childList: true, subtree: true });
      }
      const loginEl = document.getElementById("loginHost");
      if (loginEl) {
        const lobs = new MutationObserver(() => applyLayoutState());
        lobs.observe(loginEl, { attributes: true, attributeFilter: ["hidden"] });
      }
      const sideEl = document.getElementById("side");
      if (sideEl) {
        const sobs = new MutationObserver(() => applyLayoutState());
        sobs.observe(sideEl, { attributes: true, attributeFilter: ["hidden"] });
      }
      if (main) {
        const mobs = new MutationObserver(() => onRouteMaybeChanged());
        mobs.observe(main, { childList: true, subtree: false, attributes: true, attributeFilter: ["hidden"] });
      }
    }

    document.addEventListener("click", (ev) => {
      if (DOM && !DOM.menu.hidden && !placeWrap.contains(ev.target)) closeMenu();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.defaultPrevented || !isAuthenticatedPanel() || document.querySelector?.("#layers [aria-modal=true]")) return;
      if ((ev.altKey && ev.code === "KeyI") || (ev.ctrlKey && ev.shiftKey && ev.code === "KeyI")) {
        ev.preventDefault();
        toggle();
      } else if (ev.key === "Escape" && STATE.open) {
        if (dictation) dictation.cancel(true);
        else if (!DOM.menu.hidden) closeMenu();
        else if (STATE.placement === "float" || isMobileViewport()) close();
      }
    });
    window.addEventListener("pagehide", () => { dictation?.cancel(); });
    document.addEventListener("visibilitychange", () => { if (document.hidden) dictation?.cancel(); });
    window.addEventListener("hashchange", onRouteMaybeChanged);
    window.addEventListener("popstate", onRouteMaybeChanged);
    window.addEventListener("resize", () => applyLayoutState());
    window.addEventListener("kaskad:ai-updated", (e) => {
      if (isAuthenticatedPanel() && (STATE.open || STATE.loadedOnce)) {
        if (e?.detail?.memoryCleared) {
          STATE.suggested = [];
          DOM.msgs.replaceChildren();
          showQuick(true);
        }
        refreshStatus(!!e?.detail?.memoryCleared);
      }
    });

    applyLayoutState();
    return DOM;
  }

  // The user clicks "Hand to AI" after sign-in. Only the preset, shown in
  // the wizard, goes to chat. Leave any unfinished text or dictation intact.
  function handNodeToAi(text, backLabel) {
    if (window.KaskadTelegram) return false;
    mountDom();
    if (!DOM || !isAuthenticatedPanel() || STATE.busy || dictation || DOM.input.value.trim() || !text) return false;
    if (isMobileViewport()) STATE.sheet = "full";
    STATE.nodeReturn = backLabel;
    open();
    sendPrompt(text, "text");
    return true;
  }

  function open(placement) {
    if (window.KaskadTelegram) return window.KaskadTelegram.openChat();
    mountDom();
    if (!DOM || !isAuthenticatedPanel()) return;
    if (placement && PLACEMENTS.indexOf(placement) >= 0) {
      STATE.placement = placement;
      savePref(STORAGE_MODE_KEY, placement);
    }
    STATE.open = true;
    applyLayoutState();
    if (STATE.scrollOnOpen) {
      DOM.msgs.scrollTop=DOM.msgs.scrollHeight;
      STATE.scrollOnOpen=false;
    }
    renderChips(buildContextChips());
    refreshStatus(false);
    setTimeout(() => {
      if (DOM && DOM.input && !isMobileViewport()) DOM.input.focus();
    }, 40);
  }

  function close() {
    if (!DOM) return;
    closeMenu();
    DOM.commands.hide();
    dictation?.cancel();
    if (DOM.msgs.querySelectorAll) DOM.msgs.querySelectorAll("[data-private-result]").forEach((x) => x.remove());
    STATE.open = false;
    applyLayoutState();
  }

  function toggle() {
    if (!isAuthenticatedPanel()) return;
    if (STATE.open) close();
    else open();
  }

  async function boot() {
    if (detectLang() === "en" && !(window.KASKAD_I18N_ADD_EN && window.KASKAD_I18N_ADD_EN["ai-popup"])) {
      const K = window.KaskadPanel;
      if (K && typeof K.loadScript === "function") {
        try {
          await K.loadScript("ai-popup-i18n-en.js");
        } catch (_e) {
          /* fallback to RU */
        }
      }
    }
    mountDom();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }

  window.KaskadAiPopup = Object.freeze({
    open,
    close,
    toggle,
    setPlacement,
    handNodeToAi,
    refreshStatus,
    sendPrompt,
    resolveApiUrl,
    syncHead: ensureTriggerMounted,
  });
})();
