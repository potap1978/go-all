/* Kaskad 3.4 — Integrations (Outgoing Webhooks & Neutral REST API) + Embeddable Inline User Limits & 90-Day Area Chart.
   Exposes:
     - window.KaskadLimitsApi  (panel part for Integrations: Webhooks & REST API)
     - window.KaskadLimitsUI   ({ renderUserInlineDrawer(container, user, opts), computeUserLimitStatus(user, opts) })
   Strict CSP: pure DOM element creation, zero inline style attributes, zero HTML string parsing. */
"use strict";

(function (g) {
  var ID = "limits-api";
  var SVG_NS = "http://www.w3.org/2000/svg";
  var HTTPS_PREFIX = ["https", ":", "/", "/"].join("");
  var KB = 1024, MB = 1048576, GB = 1073741824, TB = 1099511627776;
  var DEFAULT_SCOPES = [
    "health:read", "metrics:read", "users:read", "users:write",
    "limits:write", "exits:read", "exits:write", "mcp:read", "mcp:operator"
  ];
  var DEFAULT_EVENTS = [
    "quota.warn80", "quota.exceeded", "access.expired", "ip_limit.exceeded",
    "exit.down", "exit.up", "host.nic_drops", "migration.done", "tls.renewed"
  ];
  var EVENT_LABEL = {
    "quota.warn80": "lim.event.quota.warn80", "quota.exceeded": "lim.event.quota.exceeded",
    "access.expired": "lim.event.access.expired", "ip_limit.exceeded": "lim.event.ip_limit.exceeded",
    "exit.down": "lim.event.exit.down", "exit.up": "lim.event.exit.up",
    "host.nic_drops": "lim.event.host.nic_drops", "migration.done": "lim.event.migration.done",
    "tls.renewed": "lim.event.tls.renewed", "*": "lim.event.all"
  };
  var areaGradSeq = 0;

  function currentLang() {
    var docLang = (g.document && g.document.documentElement && typeof g.document.documentElement.getAttribute === "function" && g.document.documentElement.getAttribute("lang")) || "ru";
    return String(docLang).toLowerCase().indexOf("en") === 0 ? "en" : "ru";
  }

  function dictValue(key) {
    var K = g.KaskadPanel;
    if (K && typeof K.t === "function") {
      var got = K.t(key);
      if (got && got !== key) { return got; }
    }
    if (currentLang() === "en") {
      var enBag = g.KASKAD_I18N_ADD_EN && g.KASKAD_I18N_ADD_EN[ID];
      if (enBag && typeof enBag[key] === "string") { return enBag[key]; }
    }
    var bag = g.KASKAD_I18N_ADD && g.KASKAD_I18N_ADD[ID];
    if (bag && typeof bag[key] === "string") { return bag[key]; }
    return key;
  }

  function t(key, vars) {
    var K = g.KaskadPanel;
    if (K && typeof K.t === "function") {
      var kRes = K.t(key, vars);
      if (kRes && kRes !== key) { return kRes; }
    }
    var s = dictValue(key);
    if (vars && typeof s === "string") {
      s = s.replace(/\{(\w+)\}/g, function (m, k) {
        return Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m;
      });
    }
    return s;
  }

  function decSep(lang) {
    return (lang || currentLang()) === "en" ? "." : ",";
  }

  function formatBytes(bytes, lang) {
    var L = lang || currentLang();
    var sep = decSep(L);
    var b = Math.max(0, Number(bytes) || 0);
    var uB = t("lim.uB") !== "lim.uB" ? t("lim.uB") : "B";
    var uKB = t("lim.uKB") !== "lim.uKB" ? t("lim.uKB") : "KB";
    var uMB = t("lim.uMB") !== "lim.uMB" ? t("lim.uMB") : "MB";
    var uGB = t("lim.uGB") !== "lim.uGB" ? t("lim.uGB") : "GB";
    var uTB = t("lim.uTB") !== "lim.uTB" ? t("lim.uTB") : "TB";
    if (b < KB) { return Math.round(b) + " " + uB; }
    if (b < MB) { return (b / KB).toFixed(1).replace(".", sep).replace(/[.,]0$/, "") + " " + uKB; }
    if (b < GB) { return (b / MB).toFixed(1).replace(".", sep).replace(/[.,]0$/, "") + " " + uMB; }
    if (b < TB) { return (b / GB).toFixed(1).replace(".", sep).replace(/[.,]0$/, "") + " " + uGB; }
    return (b / TB).toFixed(2).replace(".", sep).replace(/0$/, "").replace(/[.,]$/, "") + " " + uTB;
  }

  function formatGbNumber(gb) {
    var n = Math.max(0, Number(gb) || 0);
    var value = n > 0 && n < 0.001 ? "<0.001" : String(Number(n.toFixed(3)));
    return value.replace(".", decSep());
  }

  // Keep the shortest decimal that converts back to the exact stored byte count.
  function quotaGbOf(bytes) {
    var count = Number(bytes);
    if (!(count > 0)) { return 0; }
    var gb = count / GB;
    for (var i = 0; i <= 10; i++) {
      var n = Number(gb.toFixed(i));
      if (Math.round(n * GB) === count) { return n; }
    }
    return gb;
  }

  function parseQuotaInput(raw) {
    if (raw === null || raw === undefined) { return null; }
    var s = String(raw).trim();
    if (!s || s === "0") { return null; }
    var head = s.split("/")[0].trim().toLowerCase().replace(",", ".");
    var units = [
      ["\u0442\u0431", TB], ["tb", TB], ["tib", TB],
      ["\u0433\u0431", GB], ["gb", GB], ["gib", GB],
      ["\u043c\u0431", MB], ["mb", MB], ["mib", MB],
      ["\u043a\u0431", KB], ["kb", KB], ["kib", KB],
      ["\u0431", 1], ["b", 1]
    ];
    for (var i = 0; i < units.length; i++) {
      var suf = units[i][0], mult = units[i][1];
      if (head.slice(-suf.length) === suf) {
        var numStr = head.slice(0, -suf.length).trim();
        var f = Number(numStr);
        if (!isFinite(f) || f < 0) { return NaN; }
        return f === 0 ? null : Math.round(f * mult);
      }
    }
    var n = Number(head);
    if (!isFinite(n) || n < 0) { return NaN; }
    if (n === 0) { return null; }
    return n <= 100000 ? Math.round(n * GB) : Math.round(n);
  }

  function shortenPagePath(path) {
    var s = String(path || "");
    if (!s) { return ""; }
    var m = s.match(/^(\/p\/)([A-Za-z0-9_-]{8,})$/);
    if (m && m[2].length > 10) {
      return m[1] + m[2].slice(0, 4) + "\u2026" + m[2].slice(-3);
    }
    return s;
  }

  function normalizeIsoDate(raw, tsFallback) {
    if (raw !== null && raw !== undefined && raw !== "") {
      var s = String(raw).trim();
      var mIso = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
      if (mIso) { return mIso[1] + "-" + mIso[2] + "-" + mIso[3]; }
      var mDot = s.match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
      if (mDot) { return mDot[3] + "-" + mDot[2] + "-" + mDot[1]; }
      if (/^\d{9,12}$/.test(s)) {
        tsFallback = Number(s);
      }
    }
    if (tsFallback && Number(tsFallback) > 0) {
      var d = new Date(Number(tsFallback) * 1000);
      if (!isNaN(d.getTime())) {
        var yy = d.getUTCFullYear();
        var mm = String(d.getUTCMonth() + 1).padStart(2, "0");
        var dd = String(d.getUTCDate()).padStart(2, "0");
        return yy + "-" + mm + "-" + dd;
      }
    }
    return "";
  }

  function formatDateInput(ts, isoDate, lang) {
    var norm = normalizeIsoDate(isoDate, ts);
    if (!norm) { return ""; }
    var parts = norm.split("-");
    return (lang || currentLang()) === "en" ? norm : (parts[2] + "." + parts[1] + "." + parts[0]);
  }

  function addDaysIso(iso, daysToAdd, nowDate) {
    var now = (nowDate instanceof Date) ? nowDate : new Date();
    var todayIso = now.getFullYear() + "-" +
      String(now.getMonth() + 1).padStart(2, "0") + "-" +
      String(now.getDate()).padStart(2, "0");
    var norm = normalizeIsoDate(iso, null);
    // Match extend_expiry: an expired subscription gets the full extension from today.
    var base = new Date((norm > todayIso ? norm : todayIso) + "T00:00:00Z");
    if (isNaN(base.getTime())) {
      base = new Date(todayIso + "T00:00:00Z");
    }
    base.setUTCDate(base.getUTCDate() + (Number(daysToAdd) || 30));
    return base.toISOString().slice(0, 10);
  }

  function computeCalendarDaysLeft(iso, nowDate) {
    var norm = normalizeIsoDate(iso, null);
    if (!norm) { return null; }
    var parts = norm.split("-").map(Number);
    if (parts.length !== 3 || isNaN(parts[0]) || isNaN(parts[1]) || isNaN(parts[2])) {
      return null;
    }
    var now = (nowDate instanceof Date) ? nowDate : new Date();
    var todayUtc = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
    var targetUtc = Date.UTC(parts[0], parts[1] - 1, parts[2]);
    return Math.round((targetUtc - todayUtc) / 86400000);
  }

  function ruPluralBucket(n) {
    var abs = Math.abs(Math.trunc(Number(n) || 0));
    var mod100 = abs % 100;
    var mod10 = abs % 10;
    if (mod100 >= 11 && mod100 <= 19) { return "many"; }
    if (mod10 === 1) { return "one"; }
    if (mod10 >= 2 && mod10 <= 4) { return "few"; }
    return "many";
  }

  function pluralizeDaysLeft(daysLeft) {
    if (daysLeft === null || daysLeft === undefined || isNaN(daysLeft)) {
      return { label: "", short: "" };
    }
    var d = Math.round(Number(daysLeft));
    if (d < 0) {
      return { label: t("lim.expExpired"), short: t("lim.expExpired") };
    }
    if (d === 0) {
      return { label: t("lim.expToday"), short: t("lim.expToday") };
    }
    var bucket = currentLang() === "en" ? (d === 1 ? "one" : "many") : ruPluralBucket(d);
    var urg = d <= 7;
    var labelKey = bucket === "one"
      ? (urg ? "lim.expLeft1Urg" : "lim.expLeft1")
      : (bucket === "few"
          ? (urg ? "lim.expLeftFewUrg" : "lim.expLeftFew")
          : (urg ? "lim.expLeftManyUrg" : "lim.expLeftMany"));
    var shortKey = bucket === "one"
      ? "lim.daysShort1"
      : (bucket === "few" ? "lim.daysShortFew" : "lim.daysShortMany");
    return {
      label: t(labelKey, { n: d }),
      short: t(shortKey, { n: d })
    };
  }

  function extractUserRecord(rawUser) {
    var u = rawUser && typeof rawUser === "object" ? rawUser : {};
    var inner = (u.user && typeof u.user === "object") ? u.user : u;
    var lim = (u.limits && typeof u.limits === "object") ? u.limits : ((u.limitDoc && typeof u.limitDoc === "object") ? u.limitDoc : u);

    var uid = String(inner.id || u.id || "");
    var name = String(inner.name || u.name || uid || "");
    var paused = Boolean(u.paused || inner.paused || inner.enabled === false || u.enabled === false);

    var quotaGb = 0;
    if (typeof u.quotaGb === "number" && isFinite(u.quotaGb)) {
      quotaGb = Math.max(0, u.quotaGb);
    } else {
      quotaGb = quotaGbOf(lim.quota_bytes);
    }

    var usedGb = 0;
    if (typeof u.usedGb === "number" && isFinite(u.usedGb)) {
      usedGb = Math.max(0, u.usedGb);
    } else if (lim.used_bytes !== undefined && lim.used_bytes !== null && Number(lim.used_bytes) > 0) {
      usedGb = Number(lim.used_bytes) / GB;
    }

    var expiresIso = normalizeIsoDate(
      u.expires !== undefined ? u.expires : (lim.expires_date !== undefined ? lim.expires_date : u.expires_date),
      lim.expires_at !== undefined ? lim.expires_at : u.expires_at
    );

    var fallbackDays = (typeof u.daysLeft === "number" && isFinite(u.daysLeft))
      ? Math.round(u.daysLeft)
      : ((typeof lim.days_left === "number" && isFinite(lim.days_left)) ? Math.round(lim.days_left) : null);

    var resetRaw = u.resetDay !== undefined ? u.resetDay : (lim.reset_day !== undefined ? lim.reset_day : 1);
    var resetDay = (resetRaw === "none" || resetRaw === 0 || resetRaw === "0" || resetRaw === null)
      ? "none"
      : String(Math.min(28, Math.max(1, Number(resetRaw) || 1)));

    var maxIpRaw = u.maxIp !== undefined ? u.maxIp : (lim.max_ips !== undefined ? lim.max_ips : 0);
    var maxIpNum = parseInt(String(maxIpRaw || "0"), 10);
    var maxIp = (!isFinite(maxIpNum) || maxIpNum <= 0) ? "0" : String(maxIpNum);

    var activeIps = Number(u.activeIps !== undefined ? u.activeIps : (lim.active_ips || 0)) || 0;
    var period = String(u.period || lim.period || "month") === "week" ? "week" : "month";
    var note = String(u.note !== undefined ? u.note : (lim.note || ""));

    var hwidRaw = u.hwidLimit !== undefined ? u.hwidLimit : (lim.hwid_limit !== undefined ? lim.hwid_limit : 0);
    var hwidNum = parseInt(String(hwidRaw || "0"), 10);
    var hwidLimit = (!isFinite(hwidNum) || hwidNum <= 0) ? 0 : Math.min(32, hwidNum);
    var rawHwids = Array.isArray(u.hwids) ? u.hwids : (Array.isArray(lim.hwids) ? lim.hwids : []);
    var hwids = rawHwids.filter(function (x) { return x && typeof x === "object"; }).map(function (x) {
      return {
        id: String(x.id || ""),
        hint: String(x.hint || "Client"),
        masked: String(x.masked || ""),
        first_at: Number(x.first_at || 0) || 0,
        last_at: Number(x.last_at || 0) || 0
      };
    });
    var inhRaw = u.inheritedFrom !== undefined ? u.inheritedFrom : lim.inherited_from;
    var inheritedFrom = (inhRaw === "ugroup" || inhRaw === "template") ? inhRaw : null;
    var ugroupId = String(u.ugroup || u.ugroup_id || lim.ugroup_id || "");
    if (!/^ug-[a-z0-9-]{1,24}$/.test(ugroupId)) { ugroupId = ""; }
    var rawDevs = Array.isArray(u.devices) ? u.devices : [];
    var tplIds = [];
    var pushTpl = function (cand) {
      var tid = String(cand || "");
      if (/^t-[a-z0-9-]{1,24}$/.test(tid) && tplIds.indexOf(tid) < 0) { tplIds.push(tid); }
    };
    if (Array.isArray(lim.template_ids)) lim.template_ids.forEach(pushTpl);
    pushTpl(u.template || u.tpl);
    if (u.cfg && typeof u.cfg === "object") {
      Object.keys(u.cfg).forEach(function (sec) {
        if (u.cfg[sec] && typeof u.cfg[sec] === "object") { pushTpl(u.cfg[sec].tpl); }
      });
    }
    var devices = rawDevs.filter(function (d) { return d && typeof d === "object" && /^d-[0-9a-f]{6,12}$/.test(String(d.id || "")); }).map(function (d) {
      pushTpl(d.template || d.tpl);
      if (d.cfg && typeof d.cfg === "object") {
        Object.keys(d.cfg).forEach(function (sec) {
          if (d.cfg[sec] && typeof d.cfg[sec] === "object") { pushTpl(d.cfg[sec].tpl); }
        });
      }
      return { id: String(d.id), name: String(d.name || d.id) };
    });
    var devLimMap = (lim.device_limits && typeof lim.device_limits === "object") ? lim.device_limits : {};

    return {
      uid: uid,
      name: name,
      paused: paused,
      quotaGb: quotaGb,
      usedGb: usedGb,
      expiresIso: expiresIso,
      fallbackDays: fallbackDays,
      resetDay: resetDay,
      maxIp: maxIp,
      activeIps: activeIps,
      hwidLimit: hwidLimit,
      hwids: hwids,
      inheritedFrom: inheritedFrom,
      inheritQuota: !!(lim.inherited_fields && lim.inherited_fields.quota_bytes),
      inheritIps: !!(lim.inherited_fields && lim.inherited_fields.max_ips),
      quotaDefault: quotaGbOf(lim.quota_default),
      ipsDefault: Number(lim.ips_default || 0),
      accessVer: lim.access_ver,
      noMetrics: lim.metrics_db === false,
      ugroupId: ugroupId,
      templateIds: tplIds,
      devices: devices,
      deviceLimits: devLimMap,
      period: period,
      note: note,
      series: (u.series && typeof u.series === "object") ? u.series : null
    };
  }

  function computeUserLimitStatus(user, opts) {
    var rec = extractUserRecord(user);
    var nowDate = (opts && opts.nowDate instanceof Date) ? opts.nowDate : new Date();
    var daysLeft = rec.expiresIso ? computeCalendarDaysLeft(rec.expiresIso, nowDate) : rec.fallbackDays;
    var quotaBytes = Math.round(rec.quotaGb * GB);
    var usedBytes = Math.round(rec.usedGb * GB);
    var pct = quotaBytes > 0
      ? Math.min(100, Math.max(0, Math.round((usedBytes / quotaBytes) * 1000) / 10))
      : 0;
    var pctRounded = Math.round(pct);
    // Rounded percentages can show 100 even with bytes left. Use the same thresholds as the server.
    var isHighQuota = quotaBytes > 0 && usedBytes >= Math.floor(quotaBytes * 0.8);
    var quotaReached = quotaBytes > 0 && usedBytes >= quotaBytes;
    var quotaTone = isHighQuota ? (usedBytes >= Math.floor(quotaBytes * 0.95) ? "bad" : "warn") : "";
    var isSoonExpiry = daysLeft !== null && daysLeft !== undefined && daysLeft <= 7;
    var isExpired = daysLeft !== null && daysLeft !== undefined && daysLeft < 0;
    var isDanger = Boolean(isHighQuota || isSoonExpiry);

    var pl = pluralizeDaysLeft(daysLeft);
    var daysLabel = pl.label;
    var daysShort = pl.short;

    var warning = "";
    if (quotaReached && !isExpired) warning = t("lim.scopeReached");
    else if (isSoonExpiry && daysLabel) warning = daysLabel;
    else if (isHighQuota) warning = t("lim.quotaNearEnd");
    var warningSuffix = warning ? " \u00b7 " + warning : "";

    var usedStr = formatGbNumber(rec.usedGb);
    var quotaStr = formatGbNumber(rec.quotaGb);
    var expFormatted = rec.expiresIso ? formatDateInput(null, rec.expiresIso, currentLang()) : "";

    var badgeText;
    if (rec.paused) {
      badgeText = t("lim.pausedUsedBadge", { used: usedStr });
    } else if (isDanger) {
      var baseQuota = rec.quotaGb > 0
        ? t("lim.quotaOfBadge", { used: usedStr, quota: quotaStr })
        : (usedStr + " " + t("lim.uGB"));
      badgeText = "\u26a0 " + baseQuota + warningSuffix;
    } else if (rec.quotaGb > 0) {
      badgeText = t("lim.quotaOfBadge", { used: usedStr, quota: quotaStr }) +
        (expFormatted ? t("lim.untilSuffix", { date: expFormatted }) : "");
    } else {
      badgeText = t("lim.unlimUsedBadge", { used: usedStr }) +
        (expFormatted ? t("lim.untilSuffix", { date: expFormatted }) : "");
    }

    return {
      uid: rec.uid,
      paused: rec.paused,
      usedGb: rec.usedGb,
      quotaGb: rec.quotaGb,
      remainingGb: rec.quotaGb > 0 ? Math.max(0, quotaBytes - usedBytes) / GB : null,
      pct: pct,
      pctRounded: pctRounded,
      expiresIso: rec.expiresIso,
      expiresFormatted: expFormatted,
      daysLeft: daysLeft,
      daysLabel: daysLabel,
      daysShort: daysShort,
      warning: warning,
      warningSuffix: warningSuffix,
      badgeText: badgeText,
      isHighQuota: isHighQuota,
      quotaTone: quotaTone,
      isSoonExpiry: isSoonExpiry,
      isExpired: isExpired,
      isDanger: isDanger
    };
  }

  function formatRelativeAge(ts, nowSec) {
    if (!ts) { return t("lim.tokNeverUsed"); }
    var now = nowSec || Math.floor(Date.now() / 1000);
    var diff = Math.max(0, now - Number(ts));
    if (diff < 60) { return t("lim.tokUsedJustNow"); }
    if (diff < 3600) { return t("lim.tokUsedMin", { n: Math.floor(diff / 60) }); }
    if (diff < 86400) { return t("lim.tokUsedHour", { n: Math.floor(diff / 3600) }); }
    return t("lim.tokUsedDay", { n: Math.floor(diff / 86400) });
  }

  // ── Safe DOM & SVG Builders (Pure createElement, zero style attribute) ────

  function safeReplaceChildren(parent) {
    if (!parent) { return; }
    var valid = [];
    var pushNode = function (ch) {
      if (ch === null || ch === undefined || ch === false) { return; }
      if (Array.isArray(ch)) {
        ch.forEach(pushNode);
      } else if (typeof ch === "string" || typeof ch === "number") {
        valid.push(g.document.createTextNode(String(ch)));
      } else {
        valid.push(ch);
      }
    };
    for (var i = 1; i < arguments.length; i++) {
      pushNode(arguments[i]);
    }
    if (typeof parent.replaceChildren === "function") {
      parent.replaceChildren.apply(parent, valid);
    } else {
      while (parent.firstChild) { parent.removeChild(parent.firstChild); }
      valid.forEach(function (n) { parent.appendChild(n); });
    }
  }

  function el(tag, props, kids) {
    var node = g.document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (k) {
        var v = props[k];
        if (v === null || v === undefined || v === false) { return; }
        if (k === "class") { node.className = String(v); }
        else if (k === "text") { node.textContent = String(v); }
        else if (k === "value") { node.value = String(v); }
        else if (k === "checked") { node.checked = !!v; }
        else if (k === "selected") { node.selected = !!v; }
        else if (k === "disabled") { node.disabled = !!v; }
        else if (k === "hidden") { node.hidden = !!v; }
        else if (k === "on") {
          Object.keys(v).forEach(function (ev) { node.addEventListener(ev, v[ev]); });
        } else if (/^on/i.test(k) || k === "style" || k === "srcdoc") {
          return;
        } else {
          node.setAttribute(k, v === true ? "" : String(v));
        }
      });
    }
    appendKids(node, kids);
    return node;
  }

  function appendKids(node, kids) {
    if (kids === null || kids === undefined || kids === false) { return node; }
    var list = Array.isArray(kids) ? kids : [kids];
    list.forEach(function (c) {
      if (c === null || c === undefined || c === false) { return; }
      if (Array.isArray(c)) {
        appendKids(node, c);
        return;
      }
      node.appendChild((typeof c === "string" || typeof c === "number") ? g.document.createTextNode(String(c)) : c);
    });
    return node;
  }

  function svgEl(tag, attrs, kids) {
    var node = g.document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false || k === "style") { return; }
        node.setAttribute(k, String(v));
      });
    }
    if (kids) {
      (Array.isArray(kids) ? kids : [kids]).forEach(function (c) {
        if (c) { node.appendChild(c); }
      });
    }
    return node;
  }

  function svgIcon(kind, size) {
    var sz = size || 16;
    var s = svgEl("svg", {
      viewBox: "0 0 16 16",
      width: String(sz),
      height: String(sz),
      "aria-hidden": "true",
      focusable: "false"
    });
    var addPath = function (d, strokeOnly) {
      var p = svgEl("path", { d: d });
      if (!strokeOnly) {
        p.setAttribute("fill-rule", "evenodd");
        p.setAttribute("clip-rule", "evenodd");
      }
      s.appendChild(p);
    };
    if (kind === "plus") {
      s.setAttribute("fill", "currentColor");
      addPath("M8 1.75a.75.75 0 0 1 .75.75v4.75h4.75a.75.75 0 0 1 0 1.5H8.75v4.75a.75.75 0 0 1-1.5 0V8.75H2.5a.75.75 0 0 1 0-1.5h4.75V2.5A.75.75 0 0 1 8 1.75");
    } else if (kind === "copy") {
      s.setAttribute("fill", "currentColor");
      addPath("M12 2.5H8A1.5 1.5 0 0 0 6.5 4v1H8a3 3 0 0 1 3 3v1.5h1A1.5 1.5 0 0 0 13.5 8V4A1.5 1.5 0 0 0 12 2.5M11 11h1a3 3 0 0 0 3-3V4a3 3 0 0 0-3-3H8a3 3 0 0 0-3 3v1H4a3 3 0 0 0-3 3v4a3 3 0 0 0 3 3h4a3 3 0 0 0 3-3zM4 6.5h4A1.5 1.5 0 0 1 9.5 8v4A1.5 1.5 0 0 1 8 13.5H4A1.5 1.5 0 0 1 2.5 12V8A1.5 1.5 0 0 1 4 6.5");
    } else if (kind === "link") {
      s.setAttribute("fill", "none");
      s.setAttribute("stroke", "currentColor");
      s.setAttribute("stroke-width", "1.5");
      s.setAttribute("stroke-linecap", "round");
      s.setAttribute("stroke-linejoin", "round");
      addPath("M6.5 9.5l3-3", true);
      addPath("M7 4.5l1-1a2.5 2.5 0 0 1 3.5 3.5l-1 1", true);
      addPath("M9 11.5l-1 1A2.5 2.5 0 0 1 4.5 9l1-1", true);
    } else if (kind === "bell") {
      s.setAttribute("fill", "none");
      s.setAttribute("stroke", "currentColor");
      s.setAttribute("stroke-width", "1.5");
      s.setAttribute("stroke-linecap", "round");
      s.setAttribute("stroke-linejoin", "round");
      addPath("M4 11V7a4 4 0 0 1 8 0v4l1 1.5H3z", true);
      addPath("M6.8 14h2.4", true);
    } else {
      s.setAttribute("fill", "currentColor");
      addPath("M10.313 7.488L9 7.653v5.37a.5.5 0 0 1-.353.478l-1.62.498l-.006.001h-.008l-.007-.006l-.005-.007v-.003L7 13.979V7.653l-1.313-.165a1.5 1.5 0 0 1-1.271-1.144l-.588-2.5A1.5 1.5 0 0 1 5.288 2h5.424a1.5 1.5 0 0 1 1.46 1.844l-.588 2.5a1.5 1.5 0 0 1-1.271 1.144m2.731-.8A3 3 0 0 1 10.5 8.976v4.046a2 2 0 0 1-1.412 1.911l-1.62.499A1.52 1.52 0 0 1 5.5 13.979V8.977a3 3 0 0 1-2.544-2.29l-.588-2.5A3 3 0 0 1 5.288.5h5.424a3 3 0 0 1 2.92 3.687zM6.75 3.5a.75.75 0 0 0 0 1.5h2.5a.75.75 0 0 0 0-1.5z");
    }
    var wrap = el("span", { class: "gi", "aria-hidden": "true" });
    wrap.appendChild(s);
    return wrap;
  }

  function svgMeterBar(status) {
    var barClass = function (st) {
      return "gx-meter__bar" + (st.quotaTone ? " w2-meter-bar--" + st.quotaTone : "");
    };
    var rect = svgEl("rect", {
      x: "0",
      y: "0",
      width: status.pct.toFixed(1),
      height: "6",
      rx: "3",
      class: "w2-meter-fill"
    });
    var svg = svgEl("svg", {
      viewBox: "0 0 100 6",
      preserveAspectRatio: "none",
      class: "w2-meter-svg",
      "aria-hidden": "true",
      focusable: "false"
    }, [rect]);
    var box = el("div", { class: barClass(status) }, [svg]);
    return {
      el: box,
      rect: rect,
      update: function (next) {
        rect.setAttribute("width", next.pct.toFixed(1));
        box.className = barClass(next);
      }
    };
  }

  // ── Pure-DOM Smooth Flexible SVG Area Chart (matching K-3 charts.css) ─────

  function downsampleValues(rawVals, maxPoints) {
    var src = Array.isArray(rawVals) ? rawVals : [];
    var clean = src.map(function (v) { return Math.max(0, Number(v) || 0); });
    if (clean.length === 1) { return [clean[0], clean[0]]; }
    if (clean.length <= maxPoints) { return clean; }
    var bucketSize = clean.length / maxPoints;
    var out = [];
    for (var i = 0; i < maxPoints; i++) {
      var a = Math.floor(i * bucketSize);
      var b = Math.max(a + 1, Math.floor((i + 1) * bucketSize));
      var sum = 0, cnt = 0;
      for (var j = a; j < b && j < clean.length; j++) {
        sum += clean[j];
        cnt += 1;
      }
      out.push(cnt ? (sum / cnt) : 0);
    }
    return out;
  }

  function buildFlexibleAreaSvgNode(rawValues, isDanger) {
    var pts = downsampleValues(rawValues, 24);
    var w = 640, h = 136, padX = 10, padY = 14;
    var maxVal = 0;
    for (var i = 0; i < pts.length; i++) {
      if (pts[i] > maxVal) { maxVal = pts[i]; }
    }
    var topVal = Math.max(maxVal, 0.2) * 1.15;

    var coords = pts.map(function (v, idx) {
      var x = padX + (idx / (pts.length - 1)) * (w - padX * 2);
      var y = h - padY - (v / topVal) * (h - padY * 2);
      return [Number(x.toFixed(1)), Number(y.toFixed(1))];
    });

    var lineD = "M " + coords[0][0] + " " + coords[0][1];
    for (var k = 0; k < coords.length - 1; k++) {
      var x0 = coords[k][0], y0 = coords[k][1];
      var x1 = coords[k + 1][0], y1 = coords[k + 1][1];
      var cx = Number(((x0 + x1) / 2).toFixed(1));
      lineD += " C " + cx + " " + y0 + ", " + cx + " " + y1 + ", " + x1 + " " + y1;
    }
    var lastPt = coords[coords.length - 1];
    var baseY = h - padY;
    var areaD = lineD + " L " + lastPt[0] + " " + baseY + " L " + coords[0][0] + " " + baseY + " Z";

    areaGradSeq += 1;
    var gradId = "w2AreaGrad_" + areaGradSeq;

    var defs = svgEl("defs", null, [
      svgEl("linearGradient", { id: gradId, x1: "0", y1: "0", x2: "0", y2: "1" }, [
        svgEl("stop", { offset: "0%", class: "w2-area-stop0" }),
        svgEl("stop", { offset: "100%", class: "w2-area-stop1" })
      ])
    ]);

    var baseLine = svgEl("line", {
      x1: String(padX),
      y1: String(baseY),
      x2: String(w - padX),
      y2: String(baseY),
      class: "w2-area-gridline"
    });
    var midLine = svgEl("line", {
      x1: String(padX),
      y1: String(Math.round(h / 2)),
      x2: String(w - padX),
      y2: String(Math.round(h / 2)),
      class: "w2-area-gridline w2-area-gridline--dash"
    });
    var topLine = svgEl("line", {
      x1: String(padX),
      y1: String(padY),
      x2: String(w - padX),
      y2: String(padY),
      class: "w2-area-gridline w2-area-gridline--dash"
    });

    var fillPath = svgEl("path", {
      d: areaD,
      fill: "url(#" + gradId + ")",
      class: "w2-area-fill"
    });
    var strokePath = svgEl("path", {
      d: lineD,
      class: "kc__line w2-area-line"
    });

    var children = [defs, topLine, midLine, baseLine, fillPath, strokePath];
    var dotStep = coords.length > 16 ? 2 : 1;
    for (var m = 0; m < coords.length; m++) {
      var isLast = m === coords.length - 1;
      if (!isLast && (m % dotStep !== 0)) { continue; }
      children.push(svgEl("circle", {
        cx: String(coords[m][0]),
        cy: String(coords[m][1]),
        r: isLast ? "3.6" : "2.6",
        class: isLast ? "kc__dot w2-area-dot--now" : "kc__dot w2-area-dot"
      }));
    }

    return svgEl("svg", {
      viewBox: "0 0 " + w + " " + h,
      class: "kc__svg w2-area-svg" + (isDanger ? " w2-area-svg--danger" : ""),
      "aria-hidden": "true",
      focusable: "false"
    }, children);
  }

  // ── Pure Chart Model Builder for KaskadSpark.graph compatibility ──────────

  function buildSparkGraphModel(series, sm, lang) {
    var SPK = g.KaskadSpark;
    var L = lang || currentLang();
    var sep = decSep(L);
    var rng = (series && series.range) || "90d";
    var vals = Array.isArray(series && series.vals) ? series.vals : [];
    var n = vals.length;
    var step = Number(series && series.step) || (rng === "1d" ? 1800 : rng === "7d" ? 7200 : 86400);
    var now = Number(series && series.now) || Math.floor(Date.now() / 1000);
    var t0 = Number(series && series.t0) || (now - n * step);
    var tEnd = Number(series && series.t1) || (t0 + n * step);
    var pre = Math.max(0, Math.min(n, Number(series && series.pre) || 0));

    var max = 0;
    for (var i = 0; i < n; i++) {
      if (vals[i] !== null && vals[i] !== undefined && vals[i] > max) { max = vals[i]; }
    }
    if (!SPK || !SPK.grid) {
      return null;
    }
    var bs = SPK.grid.bytes(max, sm ? 2 : 3);
    var uNames = [t("lim.uKB"), t("lim.uMB"), t("lim.uGB")];
    var unitTpl = rng === "1d" ? "lim.unit30m" : (rng === "7d" ? "lim.unit2h" : "lim.unitDay");
    var unit = t(unitTpl, { u: uNames[bs.k] || "GB" });
    var kind = rng === "1d" ? "h" : (rng === "7d" ? "d" : (rng === "30d" ? "w" : "m"));
    if (rng === "90d" && SPK.grid.pick) {
      kind = SPK.grid.pick(t0, tEnd, ["m", "w", "d"], sm ? 6 : 4);
    }
    var tks = SPK.grid.ticks(t0, tEnd, kind, sm ? 6 : 4);
    var ax = tks.map(function (tk) {
      return { at: tk.at, t: SPK.grid.lab(kind, tk.d, L, !!sm) };
    });
    var preText = "";
    if (pre > 0 && series && series.since) {
      var sd = new Date(Number(series.since) * 1000);
      preText = t("lim.historySince", { date: SPK.grid.lab("m", sd, L, false) });
    }
    var pts = Array.isArray(series && series.points) ? series.points : [];
    return {
      vals: vals,
      pre: pre,
      preText: preText,
      unit: unit,
      sc: { step: bs.sc.step * bs.f, n: bs.sc.n, top: bs.sc.top * bs.f },
      ys: SPK.grid.labels(bs.sc, sep),
      ax: ax,
      end: t("lim.axisNow"),
      dot: "on",
      sm: !!sm,
      tip: function (idx) {
        var pt = pts[idx] || { ts: t0 + idx * step, total: vals[idx] };
        var d = new Date(Number(pt.ts) * 1000);
        var dsStr = rng === "1d"
          ? SPK.grid.lab("h", d, L, false)
          : SPK.grid.lab("m", d, L, false);
        var vStr = (vals[idx] === null || vals[idx] === undefined) ? t("lim.legNoData") : formatBytes(vals[idx], L);
        return [dsStr, vStr];
      }
    };
  }

  // ── Network & Toast Plumbing ──────────────────────────────────────────────

  function ensureStylesheet() {
    if (!g.document || !g.document.head || typeof g.document.querySelector !== "function") { return; }
    if (g.document.querySelector('link[href*="limits-api.css"]')) { return; }
    var link = g.document.createElement("link");
    link.rel = "stylesheet";
    link.href = "limits-api.css";
    g.document.head.appendChild(link);
  }

  function resolveApiUrl(path) {
    var K = g.KaskadPanel;
    var p = String(path || "");
    if (K && typeof K.apiUrl === "function") {
      return K.apiUrl(p);
    }
    var loc = g.location;
    var pathname = (loc && typeof loc.pathname === "string" && loc.pathname) ? loc.pathname : "/";
    var base = pathname.replace(/[^/]*$/, "") || "/";
    return base + p.replace(/^\//, "");
  }

  function normalizeScopesList(raw) {
    var out = Array.isArray(raw) && raw.length ? raw.slice() : DEFAULT_SCOPES.slice();
    ["mcp:read", "mcp:operator"].forEach(function (reqScope) {
      if (out.indexOf(reqScope) < 0) { out.push(reqScope); }
    });
    return out;
  }

  function apiFetch(method, path, body) {
    var K = g.KaskadPanel;
    if (K && typeof K.req === "function") {
      return K.req(method, path, body);
    }
    var url = resolveApiUrl(path);
    var headers = { "Accept": "application/json", "X-Kaskad-Lang": currentLang() };
    if (method !== "GET") {
      headers["X-Kaskad-Admin"] = "1";
      if (body !== undefined) { headers["Content-Type"] = "application/json"; }
    }
    return g.fetch(url, {
      method: method,
      credentials: "same-origin",
      cache: "no-store",
      headers: headers,
      body: body !== undefined ? JSON.stringify(body) : undefined
    }).then(function (r) {
      return r.text().then(function (txt) {
        var js = null;
        try { js = txt ? JSON.parse(txt) : {}; } catch (e) { js = {}; }
        if (!r.ok || (js && js.ok === false)) {
          var err = new Error((js && js.error) || ("HTTP " + r.status));
          err.status = r.status;
          throw err;
        }
        return js;
      });
    });
  }

  function notifyToast(msg, tone) {
    var K = g.KaskadPanel;
    if (K && typeof K.toast === "function") {
      K.toast(msg, "", tone || "success");
    }
  }

  function copyText(textVal) {
    if (!textVal) { return; }
    if (g.navigator && g.navigator.clipboard && g.navigator.clipboard.writeText) {
      g.navigator.clipboard.writeText(String(textVal)).then(function () {
        notifyToast(t("lim.copied"), "success");
      }, function () {});
    }
  }

  // ── Scope Quota Bar (device / ugroup / template default quota control) ───

  function isValidScopeRef(kind, scopeId) {
    if (kind === "device") { return /^d-[0-9a-f]{6,12}$/.test(scopeId); }
    if (kind === "ugroup") { return /^ug-[a-z0-9-]{1,24}$/.test(scopeId); }
    if (kind === "template") { return /^t-[a-z0-9-]{1,24}$/.test(scopeId); }
    return false;
  }

  function fetchScopeLimits(request, kind, scopeId) {
    if (kind === "ugroup") {
      return request("GET", "/api/gw/ugroups/" + encodeURIComponent(scopeId) + "/limits");
    }
    if (kind === "template") {
      return request("GET", "/api/gw/templates/" + encodeURIComponent(scopeId) + "/limits");
    }
    return request("GET", "/api/gw/devices/" + encodeURIComponent(scopeId) + "/limits");
  }

  function saveScopeLimits(request, kind, scopeId, payload) {
    if (kind === "ugroup") {
      return request("PUT", "/api/gw/ugroups/" + encodeURIComponent(scopeId) + "/limits", payload);
    }
    if (kind === "template") {
      return request("PUT", "/api/gw/templates/" + encodeURIComponent(scopeId) + "/limits", payload);
    }
    return request("PUT", "/api/gw/devices/" + encodeURIComponent(scopeId) + "/limits", payload);
  }

  function limitFailure(err) {
    notifyToast(err && err.message ? err.message : t("lim.writeFailed"), "danger");
  }

  function renderScopeQuotaBar(kindOrContainer, idOrKind, optsOrId, maybeOpts) {
    var container = null;
    var kind = kindOrContainer;
    var scopeId = idOrKind;
    var options = optsOrId || {};
    if (kindOrContainer && typeof kindOrContainer === "object" && typeof kindOrContainer.appendChild === "function") {
      container = kindOrContainer;
      kind = idOrKind;
      scopeId = optsOrId;
      options = maybeOpts || {};
    }
    kind = String(kind || "device");
    scopeId = String(scopeId || "");
    var request = options.fetch || apiFetch;
    var trLocal = typeof options.t === "function" ? function (k, v) {
      var res = options.t(k, v);
      return (res && res !== k) ? res : t(k, v);
    } : t;

    var initQb = Number(options.initialQuotaBytes || 0) || 0;
    var initUsed = Number(options.initialUsedBytes || 0) || 0;
    var state = {
      kind: kind,
      id: scopeId,
      quotaGb: quotaGbOf(initQb),
      usedBytes: initUsed > 0 ? initUsed : 0,
      exceeded: false,
      destroyed: false
    };

    var scopeTitle = options.label || (
      kind === "ugroup"
        ? trLocal("pp.lim.scopeGroup", { id: scopeId })
        : (kind === "template"
            ? trLocal("pp.lim.scopeTpl", { id: scopeId })
            : trLocal("pp.lim.scopeDev", { name: options.name || scopeId }))
    );
    var statusChip = el("span", { class: "gx-chip", "data-scope-quota-chip": "1" });
    var qInput = el("input", {
      type: "number",
      min: "0",
      step: "any",
      class: "gx-input gx-input--num",
      "data-scope-quota-input": "1",
      placeholder: trLocal("lim.fQuotaPh"),
      value: String(state.quotaGb)
    });
    var detail = options.detail;
    var usage = detail && el("div", { class: "kk-lim-usage", role: "status" });
    var retry = detail && el("button", { type: "button", class: "w2-inline-preset", text: trLocal("c.retry"),
      on: { click: function () { doLoad(); } } });
    if (detail) {
      qInput.placeholder = trLocal("lim.scopeNone");
      if (!state.quotaGb) qInput.value = "";
    }
    var savedQuota = qInput.value;
    qInput.setAttribute("aria-label", trLocal("lim.fQuota"));
    qInput.addEventListener("input", function () {
      var raw = String(qInput.value || "").trim();
      var num = raw === "" ? 0 : Math.max(0, Number(raw) || 0);
      state.quotaGb = isFinite(num) ? num : 0;
      syncChip();
    });

    function syncChip() {
      var L = currentLang();
      if (detail) {
        var changed = state.quotaGb !== Number(savedQuota);
        saveScopeBtn.disabled = qInput.disabled || !changed || !!(qInput.validity && !qInput.validity.valid);
        saveScopeBtn.textContent = trLocal(changed && !state.quotaGb ? "lim.scopeClear" : "lim.save");
        unlimScopeBtn.hidden = !Number(savedQuota) || !state.quotaGb;
        return;
      }
      if (state.quotaGb > 0) {
        var qBytes = Math.round(state.quotaGb * GB);
        statusChip.textContent = state.usedBytes > 0
          ? trLocal("fmt.limMeterOf", { used: formatBytes(state.usedBytes, L), quota: formatBytes(qBytes, L) })
          : formatBytes(qBytes, L);
        statusChip.className = "gx-chip " + ((state.exceeded || state.usedBytes >= qBytes) ? "gx-chip--danger" : "gx-chip--success");
      } else {
        statusChip.textContent = trLocal("lim.preUnlim");
        statusChip.className = "gx-chip";
      }
    }

    function applyDoc(doc) {
      if (!doc || typeof doc !== "object") { return; }
      var src = (doc.own && typeof doc.own === "object") ? doc.own : doc;
      var qb = Number(src.quota_bytes !== undefined ? src.quota_bytes : doc.quota_bytes) || 0;
      state.quotaGb = quotaGbOf(qb);
      if (typeof doc.used_bytes === "number") { state.usedBytes = Math.max(0, doc.used_bytes); }
      state.exceeded = Boolean(doc.quota_exceeded || doc.exceeded);
      savedQuota = qInput.value = detail && !state.quotaGb ? "" : String(state.quotaGb);
      if (detail) {
        usage.hidden = kind === "template" || typeof doc.used_bytes !== "number";
        var used = formatBytes(state.usedBytes, currentLang());
        var amount = qb && kind !== "ugroup" ? trLocal("fmt.limMeterOf", { used: used, quota: formatBytes(qb, currentLang()) }) : used;
        safeReplaceChildren(usage, !state.usedBytes && !qb ? trLocal("lim.scopeNoTraffic") : [
          el("span", { text: trLocal("lim.scopeTotal") }), el("strong", { text: amount }),
          state.exceeded && kind !== "ugroup" ? el("span", { class: "gx-chip gx-chip--danger", text: trLocal("lim.scopeReached") }) : null
        ]);
      }
      syncChip();
    }

    function doLoad() {
      if (options.skipNetwork || !isValidScopeRef(kind, scopeId)) {
        syncChip();
        return Promise.resolve(state);
      }
      qInput.disabled = unlimScopeBtn.disabled = saveScopeBtn.disabled = true;
      if (detail) safeReplaceChildren(usage, trLocal("c.loading"));
      return fetchScopeLimits(request, kind, scopeId).then(function (doc) {
        if (state.destroyed) return state;
        if (!doc || doc.ok === false || !("quota_bytes" in (doc.own || doc))) throw Error(trLocal("lim.scopeLoadError"));
        qInput.disabled = unlimScopeBtn.disabled = saveScopeBtn.disabled = false;
        applyDoc(doc);
        return state;
      }).catch(function (err) {
        if (!state.destroyed) {
          if (detail) safeReplaceChildren(usage, trLocal("lim.scopeLoadError"), retry);
          else limitFailure(err);
        }
        return state;
      });
    }

    var saveScopeBtn = el("button", {
      type: "button",
      class: "w2-inline-preset",
      "data-scope-quota-save": "1",
      text: trLocal("lim.save"),
      on: {
        click: function () {
          if (qInput.reportValidity && !qInput.reportValidity()) return;
          var qBytes = state.quotaGb > 0 ? Math.round(state.quotaGb * GB) : null;
          if (options.skipNetwork || !isValidScopeRef(kind, scopeId)) {
            syncChip();
            if (typeof options.onSave === "function") { options.onSave(state); }
            return;
          }
          qInput.disabled = unlimScopeBtn.disabled = saveScopeBtn.disabled = true;
          if (options.onBusy) options.onBusy(true);
          saveScopeLimits(request, kind, scopeId, { quota_bytes: qBytes }).then(function (doc) {
            if (options.onBusy) options.onBusy(false);
            qInput.disabled = unlimScopeBtn.disabled = saveScopeBtn.disabled = false;
            applyDoc(doc);
            notifyToast(trLocal(detail ? (state.quotaGb ? "lim.scopeSaved" : "lim.scopeRemoved") : "pp.lim.scopeSaved"), "success");
            if (typeof options.onSave === "function") { options.onSave(state, doc); }
          }, function (err) {
            if (options.onBusy) options.onBusy(false);
            qInput.disabled = unlimScopeBtn.disabled = saveScopeBtn.disabled = false;
            syncChip();
            limitFailure(err);
          });
        }
      }
    });

    var unlimScopeBtn = el("button", {
      type: "button",
      class: "w2-inline-preset",
      "data-scope-quota-unlim": "1",
      text: trLocal(detail ? "lim.scopeClear" : "lim.preUnlim"),
      on: {
        click: function () {
          state.quotaGb = 0;
          qInput.value = detail ? "" : "0";
          syncChip();
        }
      }
    });

    var barNode = el("div", {
      class: "gx-field",
      "data-scope-quota-bar": "1",
      "data-scope-quota-kind": kind,
      "data-scope-quota-id": scopeId
    }, [
      usage,
      el("div", { class: "w2-inline-lblrow" }, [
        el("span", { class: "gx-small w2-hint-2", text: scopeTitle }),
        el("div", { class: "w2-inline-presets" }, [detail ? null : statusChip, unlimScopeBtn, detail ? null : saveScopeBtn])
      ]),
      qInput,
      detail && el("div", { class: "gx-small w2-hint-2",
        text: trLocal(kind === "device" ? "lim.scopeDeviceHint" : kind === "ugroup" ? "lim.scopeGroupHint" : "lim.scopeTplHint") })
    ]);

    syncChip();
    if (options.autoLoad !== false && !options.skipNetwork && isValidScopeRef(kind, scopeId)) {
      doLoad();
    }
    if (container) {
      safeReplaceChildren(container, barNode);
    }
    return {
      el: barNode,
      root: barNode,
      state: state,
      load: doLoad,
      saveButton: saveScopeBtn,
      dirty: function () { return detail ? state.quotaGb !== Number(savedQuota) || !qInput.validity.valid : qInput.value !== savedQuota; },
      destroy: function () { state.destroyed = true; }
    };
  }

  // ── Embeddable Inline User Limits Drawer (for People / Users screen) ──────

  // Subscription registrations are independent of traffic quotas. Never send a stale limit with quota edits.
  function hwidManager(uid, options, request) {
    var K = g.KaskadPanel;
    var path = "/api/gw/users/" + encodeURIComponent(uid);
    var ready = false, busy = false, saved = "", count = 0;
    var select = el("select", { class: "gx-input", "aria-label": t("lim.hwMax"), "data-hwid-select": "1" });
    var description = el("div", { class: "gx-small w2-hint-2", text: t("lim.hwHow") });
    var info = el("div", { class: "kk-hw-count", role: "status" });
    var hint = el("div", { class: "kk-hw-warning", hidden: true });
    var list = el("div", { class: "kk-hw-list" });
    var refresh = el("button", { type: "button", class: "w2-inline-preset", text: t("lim.hwRefresh"), on: {
      click: function () { load(true); }
    } });
    var reset = el("button", { type: "button", class: "w2-inline-preset", "data-hwid-reset": "1",
      text: t("lim.hwAll"), hidden: true, on: { click: function () { remove(null); } } });
    var save = el("button", { type: "button", class: "ga-btn ga-btn--primary", text: t("lim.hwSave"),
      "data-hwid-save": "1", on: { click: function () {
        if (!ready || busy || !dirty()) return;
        commit("PUT", "/limits", { hwid_limit: Number(select.value) || null }, "lim.hwSaved");
      } } });
    var node = el("div", { class: "kk-hw", "data-hwid-manager": "1" }, [
      el("label", { class: "gx-field" }, [el("span", { class: "gx-field__l", text: t("lim.hwMax") }), select]),
      description, hint,
      el("div", { class: "w2-inline-lblrow" }, [info, el("div", { class: "w2-inline-presets" }, [refresh, reset])]),
      list
    ]);
    function dirty() { return ready && saved !== select.value; }
    function update() {
      select.disabled = !ready || busy;
      save.disabled = !dirty() || busy;
      refresh.disabled = busy;
      reset.disabled = busy || !ready;
      Array.from(list.querySelectorAll("button")).forEach(function (b) { b.disabled = busy || !ready; });
      var n = Number(select.value || select.dataset.defaultLimit || 0);
      hint.hidden = !(ready && n && count > n);
      hint.textContent = hint.hidden ? "" : t("lim.hwOver");
    }
    select.addEventListener("change", update);
    function render(doc, preserve) {
      if (!doc || !Array.isArray(doc.hwids)) throw Error(t("lim.hwError"));
      var pending = preserve && dirty() ? select.value : null;
      var inherited = doc.inherited_fields && doc.inherited_fields.hwid_limit;
      var limit = Number(doc.hwid_limit || 0);
      var fallback = Number(doc.hwid_default || (inherited && limit) || 0);
      var source = doc.hwid_default_source || inherited;
      saved = inherited || !limit ? "" : String(limit);
      select.dataset.defaultLimit = String(fallback);
      var choices = [el("option", { value: "", text: fallback
        ? t(source === "ugroup" ? "lim.hwGroup" : "lim.hwTemplate", { n: fallback }) : t("lim.hwDisabled") })];
      for (var n = 1; n <= 32; n++) choices.push(el("option", { value: String(n), text: String(n) }));
      safeReplaceChildren(select, choices);
      select.value = pending === null ? saved : pending;
      ready = true;
      count = doc.hwids.length;
      info.textContent = limit ? t("lim.hwidBoundOf", { bound: count, limit: limit }) : t("lim.hwStored", { n: count });
      reset.hidden = count < 2;
      var rows = doc.hwids.map(function (entry) {
        var name = [entry.hint, entry.masked].filter(Boolean).join(" · ");
        var dates = [];
        if (entry.first_at) dates.push(t("lim.hwFirst", { date: K.fmtDay(entry.first_at) }));
        if (entry.last_at) dates.push(t("lim.hwLast", { date: K.fmtDay(entry.last_at) }));
        return el("div", { class: "kk-hw-row", "data-hwid-badge": "1" }, [
          el("div", {}, [el("strong", { text: name }), el("div", { class: "gx-small w2-hint-2", text: dates.join(" · ") })]),
          el("button", { type: "button", class: "w2-inline-preset", "aria-label": t("lim.hwOne") + " " + name,
            text: t("lim.hwOne"), "data-hwid-unbind": "1", on: { click: function () { remove(entry); } } })
        ]);
      });
      safeReplaceChildren(list, count ? rows : el("div", { class: "kk-hw-empty", text: t(limit ? "lim.hwWaiting" : "lim.hwStart") }));
    }
    function failed(err) {
      busy = false;
      if (!ready) info.textContent = t("lim.hwError");
      update();
      if (node.isConnected) limitFailure(err);
    }
    function load(force) {
      if (busy || (ready && !force)) return;
      busy = true;
      if (!ready) info.textContent = t("c.loading");
      update();
      request("GET", path + "/limits").then(function (doc) {
        render(doc, true);
        busy = false;
        update();
      }).catch(failed);
    }
    function commit(method, suffix, body, msg) {
      busy = true;
      update();
      request(method, path + suffix, body).then(function (doc) {
        render(doc, method === "POST");
        busy = false;
        update();
        notifyToast(t(msg), "success");
        if (options.onHwidReset) options.onHwidReset();
      }).catch(failed);
    }
    function remove(entry) {
      if (busy || !ready) return;
      K.confirmDialog({
        title: t(entry ? "lim.hwOneTitle" : "lim.hwAllTitle"),
        text: entry ? [entry.hint, entry.masked].filter(Boolean).join(" · ") : t("lim.hwStored", { n: count }),
        warn: t("lim.hwRebind"), okLabel: t(entry ? "lim.hwOne" : "lim.hwAll"), danger: true
      }).then(function (yes) {
        if (!yes || !node.isConnected || busy) return;
        if (entry) commit("POST", "/hwid-unbind", { id: entry.id, first_at: entry.first_at }, "lim.hwRemoved");
        else commit("POST", "/hwid-reset", {}, "lim.hwidResetToast");
      });
    }
    return { node: node, save: save, load: load, dirty: dirty };
  }

  function renderUserInlineDrawer(container, user, opts) {
    ensureStylesheet();
    var options = opts || {};
    var request = options.fetch || apiFetch;
    var rec = extractUserRecord(user);
    var uid = rec.uid;
    var isRealUid = /^u-[0-9a-f]{8}$/.test(uid);

    var draft = {
      quotaGb: rec.quotaGb,
      usedGb: rec.usedGb,
      resetDay: rec.resetDay === "none" ? "1" : rec.resetDay,
      expiresIso: rec.expiresIso,
      maxIp: rec.inheritIps ? "inherit" : rec.maxIp,
      inheritQuota: rec.inheritQuota,
      hwidLimit: rec.hwidLimit,
      hwids: rec.hwids.slice(),
      inheritedFrom: rec.inheritedFrom,
      period: rec.period,
      note: rec.note,
      paused: rec.paused,
      range: options.range || "30d",
      seriesCache: {},
      destroyed: false
    };

    if (rec.series) {
      Object.keys(rec.series).forEach(function (rk) {
        if (Array.isArray(rec.series[rk])) {
          draft.seriesCache[rk] = { unit: "gb", vals: rec.series[rk].slice() };
        }
      });
    }
    if (options.seriesByRange && typeof options.seriesByRange === "object") {
      Object.keys(options.seriesByRange).forEach(function (rk) {
        var entry = options.seriesByRange[rk];
        if (Array.isArray(entry)) {
          draft.seriesCache[rk] = { unit: "gb", vals: entry.slice() };
        } else if (entry && Array.isArray(entry.vals)) {
          draft.seriesCache[rk] = { unit: "bytes", doc: entry, vals: entry.vals.slice() };
        }
      });
    }

    function accessValue() {
      return JSON.stringify({ quota: draft.quotaGb, inherit: draft.inheritQuota, day: draft.resetDay,
        period: draft.period, expires: draft.expiresIso, ips: draft.maxIp, hwid: draft.hwidLimit, note: draft.note });
    }
    var savedAccess = accessValue();

    function accessPatch() {
      var orig = JSON.parse(savedAccess);
      var patch = {};
      if (draft.quotaGb !== orig.quota || draft.inheritQuota !== orig.inherit ||
          draft.resetDay !== orig.day || draft.period !== orig.period) {
        patch.quota_bytes = !draft.inheritQuota && draft.quotaGb > 0 ? Math.round(draft.quotaGb * GB) : null;
        patch.quota_unlimited = !draft.inheritQuota && !draft.quotaGb && !!rec.quotaDefault;
        if (!draft.inheritQuota) {
          patch.period = draft.period;
          patch.reset_day = Number(draft.resetDay);
        }
      }
      if (draft.maxIp !== orig.ips) {
        patch.max_ips = Number(draft.maxIp) || null;
        patch.ips_unlimited = draft.maxIp === "0" && !!rec.ipsDefault;
      }
      if (draft.expiresIso !== orig.expires) patch.expires_at = draft.expiresIso || null;
      if (draft.note !== orig.note) patch.note = draft.note;
      if (!options.dialog && draft.hwidLimit !== orig.hwid) patch.hwid_limit = draft.hwidLimit || null;
      if (rec.accessVer) patch.access_ver = rec.accessVer;
      return patch;
    }

    function acceptAccess(doc, sent) {
      var fresh = extractUserRecord(doc);
      if (fresh.uid !== uid || doc.ok === false || !("quota_bytes" in doc)) throw Error(t("lim.writeFailed"));
      draft.usedGb = fresh.usedGb;
      draft.paused = fresh.paused;
      rec.noMetrics = fresh.noMetrics;
      // Retain any edits made while the request was in flight.
      if (sent !== accessValue()) {
        rec.accessVer = fresh.accessVer;
        savedAccess = sent;
        return;
      }
      rec = fresh;
      draft.quotaGb = fresh.quotaGb;
      draft.inheritQuota = fresh.inheritQuota;
      draft.resetDay = fresh.resetDay;
      draft.period = fresh.period;
      draft.maxIp = fresh.inheritIps ? "inherit" : fresh.maxIp;
      draft.expiresIso = fresh.expiresIso;
      draft.note = fresh.note;
      quotaIn.value = String(draft.quotaGb);
      resetSel.value = draft.period + ":" + draft.resetDay;
      maxIpSel.value = draft.maxIp;
      expiresIn.value = draft.expiresIso;
      noteIn.value = draft.note;
      savedAccess = accessValue();
    }

    function currentDraftStatus() {
      return computeUserLimitStatus({
        id: uid,
        name: rec.name,
        paused: draft.paused,
        quotaGb: draft.quotaGb,
        usedGb: draft.usedGb,
        expires: draft.expiresIso
      }, options);
    }

    var initSt = currentDraftStatus();
    var meter = svgMeterBar(initSt);
    var meterResetEl = el("span", { class: "gx-opt" });
    var meterValEl = el("span", { class: "gx-meter__v w2-meter-val-strong" });
    var statusPillEl = el("span", { class: "gx-chip" });
    var upInlineHintEl = el("span", { class: "gx-small w2-hint-2" });

    // Quota input + 50 GB / 100 GB / Unlimited presets (IN-PLACE sync, zero blur-swallowing rerender!)
    var presetSpecs = [
      { label: t("lim.pre50"), val: 50 },
      { label: t("lim.pre100"), val: 100 },
      { label: t("lim.preUnlim"), val: 0 }
    ];
    var presetBtns = [];
    var quotaIn = el("input", {
      type: "number",
      min: "0",
      step: "any",
      class: "gx-input gx-input--num",
      placeholder: t("lim.fQuotaPh"),
      value: String(draft.quotaGb)
    });

    presetSpecs.forEach(function (sp) {
      var pb = el("button", {
        type: "button",
        class: "w2-inline-preset" + (draft.quotaGb === sp.val ? " is-on" : ""),
        "data-quota-preset": String(sp.val),
        text: sp.label,
        on: {
          click: function () {
            draft.inheritQuota = false;
            draft.quotaGb = sp.val;
            quotaIn.value = String(sp.val);
            syncLiveStatusOnly();
          }
        }
      });
      presetBtns.push({ btn: pb, val: sp.val });
    });

    var inheritBtn = el("button", { type: "button", class: "w2-inline-preset", "data-inherit-quota": "1",
      on: { click: function () {
        draft.quotaGb = rec.quotaDefault;
        draft.inheritQuota = true;
        quotaIn.value = String(draft.quotaGb);
        syncLiveStatusOnly();
      } }
    });

    quotaIn.addEventListener("input", function () {
      draft.inheritQuota = false;
      var raw = String(quotaIn.value || "").trim();
      var num = raw === "" ? 0 : Math.max(0, Number(raw) || 0);
      draft.quotaGb = isFinite(num) ? num : 0;
      syncLiveStatusOnly();
    });

    // Server supports calendar months (days 1–28) and weeks (Mon–Sun).
    var resetOpts = [];
    for (var day = 1; day <= 28; day++) {
      resetOpts.push({ v: "month:" + day, label: day === 1 ? t("lim.resetDay1") :
        (day === 15 ? t("lim.resetDay15") : t("lim.resetDayN", { day: day })) });
    }
    for (var wd = 1; wd <= 7; wd++) {
      var weekday = new Date(2024, 0, wd).toLocaleDateString(currentLang(), { weekday: "long" });
      resetOpts.push({ v: "week:" + wd, label: t("lim.resetWeek", { day: weekday }) });
    }
    var resetSel = el("select", { class: "gx-input" }, resetOpts.map(function (ro) {
      return el("option", { value: ro.v, text: ro.label });
    }));
    resetSel.value = draft.period + ":" + draft.resetDay;
    resetSel.addEventListener("change", function () {
      var selected = resetSel.value.split(":");
      draft.inheritQuota = false;
      draft.period = selected[0];
      draft.resetDay = selected[1];
      syncLiveStatusOnly();
    });

    // Expiry date picker + +30 d / Never expires
    var expiresIn = el("input", {
      type: "date",
      class: "gx-input gx-input--num",
      value: draft.expiresIso
    });
    expiresIn.addEventListener("input", function () {
      draft.expiresIso = normalizeIsoDate(expiresIn.value, null);
      syncLiveStatusOnly();
    });
    expiresIn.addEventListener("change", function () {
      draft.expiresIso = normalizeIsoDate(expiresIn.value, null);
      syncLiveStatusOnly();
    });

    var extend30Btn = el("button", {
      type: "button",
      class: "w2-inline-preset",
      "data-expiry-action": "extend30",
      text: t("lim.extend30"),
      on: {
        click: function () {
          draft.expiresIso = addDaysIso(draft.expiresIso, 30, options.nowDate);
          expiresIn.value = draft.expiresIso;
          syncLiveStatusOnly();
          if (options.liveExtend && !options.skipNetwork && isRealUid) {
            request("POST", "/api/gw/users/" + encodeURIComponent(uid) + "/limits/extend", { days: 30, resume: true })
              .then(function () {
                notifyToast(t("lim.extendedToast"), "success");
              }, function () {});
          }
        }
      }
    });

    var foreverBtn = el("button", {
      type: "button",
      class: "w2-inline-preset",
      "data-expiry-action": "forever",
      text: t("lim.forever"),
      on: {
        click: function () {
          draft.expiresIso = "";
          expiresIn.value = "";
          syncLiveStatusOnly();
        }
      }
    });

    // Max concurrent IPs selector
    var maxIpOpts = [
      { v: "1", label: t("lim.maxIp1") },
      { v: "3", label: t("lim.maxIp3") },
      { v: "5", label: t("lim.maxIp5") },
      { v: "0", label: t("lim.maxIpUnlim") }
    ];
    if (rec.ipsDefault) {
      maxIpOpts.unshift({ v: "inherit", label: t("lim.inheritIps", { n: rec.ipsDefault }) });
    }
    if (["inherit", "0", "1", "3", "5"].indexOf(draft.maxIp) < 0) {
      maxIpOpts.splice(2, 0, { v: draft.maxIp, label: t("lim.maxIpN", { n: draft.maxIp }) });
    }
    var maxIpSel = el("select", { class: "gx-input" }, maxIpOpts.map(function (mo) {
      return el("option", { value: mo.v, selected: mo.v === draft.maxIp, text: mo.label });
    }));
    maxIpSel.value = draft.maxIp;
    maxIpSel.addEventListener("change", function () {
      draft.maxIp = maxIpSel.value;
    });

    // HWID device lock (1 key = 1 device) segmented selector + bound badges + Reset HWID
    var hwidSpecs = [
      { val: 0, label: t("lim.hwidOff") },
      { val: 1, label: t("lim.hwid1") },
      { val: 2, label: t("lim.hwid2") },
      { val: 3, label: t("lim.hwid3") },
      { val: 5, label: t("lim.hwid5") }
    ];
    if (draft.hwidLimit > 0 && [0, 1, 2, 3, 5].indexOf(draft.hwidLimit) < 0) {
      hwidSpecs.push({ val: draft.hwidLimit, label: t("lim.hwidN", { n: draft.hwidLimit }) });
    }
    var hwidBtns = [];
    var hwidStatusRow = el("div", { class: "w2-inline-lblrow", "data-hwid-status": "1" });
    var hwidResetBtn = el("button", {
      type: "button",
      class: "w2-inline-preset",
      "data-hwid-reset": "1",
      text: t("lim.hwidReset"),
      on: {
        click: function () {
          var finishHwidReset = function (serverDoc) {
            draft.hwids = (serverDoc && Array.isArray(serverDoc.hwids)) ? serverDoc.hwids.slice() : [];
            applyBackToUserObj();
            syncHwidStatusInPlace();
            notifyToast(t("lim.hwidResetToast"), "success");
            if (typeof options.onHwidReset === "function") {
              options.onHwidReset(user, currentDraftStatus());
            }
          };
          if (options.skipNetwork || !isRealUid) {
            finishHwidReset(null);
            return;
          }
          var hwidResetPath = "/api/gw/users/" + encodeURIComponent(uid) + "/hwid-reset";
          hwidResetBtn.disabled = true;
          var resetHwid = function () { return request("POST", hwidResetPath, {}); };
          (options.confirmReset ? options.confirmReset(true).then(function (ok) {
            if (ok) return resetHwid();
            return false;
          }) : resetHwid())
            .then(function (doc) {
              hwidResetBtn.disabled = false;
              if (doc !== false) finishHwidReset(doc);
            }, function (err) {
              hwidResetBtn.disabled = false;
              limitFailure(err);
            });
        }
      }
    });

    function syncHwidStatusInPlace() {
      hwidBtns.forEach(function (entry) {
        var on = draft.hwidLimit === entry.val;
        entry.btn.classList.toggle("is-on", on);
        entry.btn.setAttribute("aria-pressed", on ? "true" : "false");
      });
      var infoText = draft.hwidLimit > 0
        ? t("lim.hwidBoundOf", { bound: draft.hwids.length, limit: draft.hwidLimit })
        : (draft.hwids.length > 0 ? t("lim.hwidBoundUnlim", { bound: draft.hwids.length }) : t("lim.hwidHintOff"));
      var leftKids = [el("span", { class: "gx-small w2-hint-2", text: infoText })];
      if (draft.inheritedFrom === "ugroup" || draft.inheritedFrom === "template") {
        leftKids.push(el("span", {
          class: "gx-chip",
          "data-inherited-from": draft.inheritedFrom,
          text: t(draft.inheritedFrom === "ugroup" ? "lim.inhGroup" : "lim.inhTemplate")
        }));
      }
      draft.hwids.forEach(function (hw) {
        var fam = String(hw.hint || "Client").split(" \u00b7 ")[0];
        var badgeLabel = hw.masked ? (fam + " \u00b7 " + hw.masked) : fam;
        leftKids.push(el("span", {
          class: "gx-chip",
          "data-hwid-badge": "1",
          title: hw.hint || "",
          text: badgeLabel
        }));
      });
      safeReplaceChildren(
        hwidStatusRow,
        el("div", { class: "w2-inline-presets" }, leftKids),
        hwidResetBtn
      );
    }

    if (!options.dialog) hwidSpecs.forEach(function (sp) {
      var hb = el("button", {
        type: "button",
        class: "w2-inline-preset" + (draft.hwidLimit === sp.val ? " is-on" : ""),
        "data-hwid-limit": String(sp.val),
        "aria-pressed": draft.hwidLimit === sp.val ? "true" : "false",
        text: sp.label,
        on: {
          click: function () {
            draft.hwidLimit = sp.val;
            syncHwidStatusInPlace();
          }
        }
      });
      hwidBtns.push({ btn: hb, val: sp.val });
    });

    // Per-device, group & template compact scope quota configurator (L1/L2)
    var scopeTargets = [];
    rec.devices.forEach(function (d) {
      var dl = rec.deviceLimits[d.id] || {};
      scopeTargets.push({
        key: "device:" + d.id,
        kind: "device",
        id: d.id,
        name: d.name,
        label: t("pp.lim.scopeDev", { name: d.name }),
        quotaBytes: Number(dl.quota_bytes || 0) || 0,
        usedBytes: Number(dl.used_bytes || 0) || 0
      });
    });
    if (rec.ugroupId) {
      scopeTargets.push({
        key: "ugroup:" + rec.ugroupId,
        kind: "ugroup",
        id: rec.ugroupId,
        name: rec.ugroupId,
        label: t("pp.lim.scopeGroup", { id: rec.ugroupId }),
        quotaBytes: 0,
        usedBytes: 0
      });
    }
    rec.templateIds.forEach(function (tid) {
      scopeTargets.push({
        key: "template:" + tid,
        kind: "template",
        id: tid,
        name: tid,
        label: t("pp.lim.scopeTpl", { id: tid }),
        quotaBytes: 0,
        usedBytes: 0
      });
    });

    var scopeSectionEl = null;
    var activeScopeBar = null;
    var openScopeBtn, scopeBack, scopeValue, leaveScope;
    var deviceOnly = scopeTargets.every(function (scope) { return scope.kind === "device"; });
    var oneDevice = deviceOnly && scopeTargets.length === 1;
    if (scopeTargets.length > 0) {
      var scopeBarHost = el("div", { "data-scope-bar-host": "1" });
      var scopeSel = scopeTargets.length > 1
        ? el("select", { class: "gx-input", "data-scope-target": "1" }, scopeTargets.map(function (stItem, idx) {
            return el("option", { value: stItem.key, selected: idx === 0, text: stItem.label });
          }))
        : null;
      var selectedScope;
      var mountSelectedScope = function (key, loadFromServer) {
        if (activeScopeBar && activeScopeBar.destroy) { activeScopeBar.destroy(); }
        var found = scopeTargets[0];
        for (var si = 0; si < scopeTargets.length; si++) {
          if (scopeTargets[si].key === key) { found = scopeTargets[si]; break; }
        }
        selectedScope = key;
        activeScopeBar = renderScopeQuotaBar(scopeBarHost, found.kind, found.id, {
          fetch: request,
          t: options.t,
          name: found.name,
          label: options.dialog ? t("lim.fQuota") : found.label,
          detail: !!options.dialog,
          onBusy: function (busy) {
            if (scopeSel) scopeSel.disabled = busy;
            if (scopeBack) scopeBack.disabled = busy;
          },
          initialQuotaBytes: found.quotaBytes,
          initialUsedBytes: found.usedBytes,
          autoLoad: Boolean(loadFromServer),
          skipNetwork: Boolean(options.skipNetwork),
          onSave: function (state, doc) {
            if (options.onScopeSave) options.onScopeSave(state, doc);
            if (options.dialog && found.kind !== "device" && savedAccess === accessValue()) {
              var before = savedAccess;
              request("GET", "/api/gw/users/" + encodeURIComponent(uid) + "/limits").then(function (updated) {
                if (draft.destroyed || before !== accessValue()) return;
                acceptAccess(updated, before);
                syncLiveStatusOnly();
              }).catch(limitFailure);
            }
            else if (options.onSave) options.onSave(user, currentDraftStatus());
            if (!options.dialog || draft.destroyed || !activeScopeBar || activeScopeBar.state !== state) return;
            found.quotaBytes = Math.round(state.quotaGb * GB);
            found.usedBytes = state.usedBytes;
            leaveScope();
          }
        });
        if (options.dialog) {
          activeScopeBar.saveButton.className = "ga-btn ga-btn--primary";
          dialog.setFoot([scopeBack, activeScopeBar.saveButton]);
        }
      };
      if (scopeSel) {
        scopeSel.addEventListener("change", function () {
          var next = scopeSel.value;
          if (options.discardScope && activeScopeBar.dirty()) {
            scopeSel.value = selectedScope;
            options.discardScope().then(function (ok) {
              if (!ok || draft.destroyed) return;
              scopeSel.value = next;
              mountSelectedScope(next, true);
            });
            return;
          }
          mountSelectedScope(next, true);
        });
      }
      if (!options.dialog) mountSelectedScope(scopeTargets[0].key, scopeTargets[0].kind !== "device");
      scopeSectionEl = el("div", { class: "gx-field", "data-scope-quotas": "1" }, [
        el("label", { class: "gx-field__l", text: options.dialog && !scopeSel ? scopeTargets[0].label : t(options.dialog && deviceOnly ? "lim.oneDevice" : "pp.lim.scopeLabel") }),
        scopeSel,
        scopeBarHost
      ]);
    }

    // Admin note input (in-place state update, zero rerender on input/blur)
    var noteIn = el("input", {
      type: "text",
      class: "gx-input",
      maxlength: "240",
      placeholder: t("lim.fNotePh"),
      value: draft.note
    });
    noteIn.addEventListener("input", function () {
      draft.note = noteIn.value;
    });

    // Smooth Flexible SVG Area Traffic Chart with 1d / 7d / 30d / 90d tabs
    var chartMetaEl = el("div", { class: "w2-inline-chart__sub" });
    var chartSvgHost = el("div", { class: "w2-area-wrap", "data-inline-chart": "1" });
    var chartSumEl = el("div", { class: "gx-small w2-hint-2", "data-inline-sum": "1" });

    var rangeSpecs = [
      { id: "1d", label: t("lim.r1d") },
      { id: "7d", label: t("lim.r7d") },
      { id: "30d", label: t("lim.r30d") },
      { id: "90d", label: t("lim.r90d") }
    ];
    var rangeBtns = [];
    rangeSpecs.forEach(function (sp) {
      var rb = el("button", {
        type: "button",
        "data-range": sp.id,
        "aria-pressed": draft.range === sp.id ? "true" : "false",
        text: sp.label,
        on: {
          click: function () {
            draft.range = sp.id;
            rangeBtns.forEach(function (b) {
              b.setAttribute("aria-pressed", b === rb ? "true" : "false");
            });
            renderAreaChartInPlace();
            ensureRangeSeries(sp.id);
          }
        }
      });
      rangeBtns.push(rb);
    });

    function currentChartValuesGb() {
      var cached = draft.seriesCache[draft.range];
      if (cached && Array.isArray(cached.vals) && cached.vals.length) {
        if (cached.unit === "bytes") {
          return cached.vals.map(function (b) { return Math.max(0, Number(b) || 0) / GB; });
        }
        return cached.vals.map(function (v) { return Math.max(0, Number(v) || 0); });
      }
      return [];
    }

    function renderAreaChartInPlace() {
      var stNow = currentDraftStatus();
      var valsGb = currentChartValuesGb();
      var cache = draft.seriesCache[draft.range];
      if (!cache || !cache.vals.some(function (v) { return typeof v === "number" && isFinite(v); })) {
        chartMetaEl.textContent = "";
        chartSumEl.textContent = "";
        safeReplaceChildren(chartSvgHost, t(!cache && isRealUid && !options.skipNetwork ? "lim.chartLoading" : "lim.legNoData"));
        return;
      }
      var peakGb = 0;
      var sumGb = 0;
      for (var i = 0; i < valsGb.length; i++) {
        if (valsGb[i] > peakGb) { peakGb = valsGb[i]; }
        sumGb += valsGb[i];
      }
      var L = currentLang();
      var usedFmt = formatBytes(draft.usedGb * GB, L);
      var peakFmt = formatBytes(peakGb * GB, L);
      chartMetaEl.textContent = t("lim.chartMeta", { used: usedFmt, peak: peakFmt });

      var model = cache.doc && buildSparkGraphModel(cache.doc, g.innerWidth < 600, L);
      var graph = model && g.KaskadSpark.graph ? g.KaskadSpark.graph(model) : buildFlexibleAreaSvgNode(valsGb, stNow.isDanger);
      safeReplaceChildren(chartSvgHost, graph);
      chartSvgHost.classList.toggle("w2-area-svg--danger", stNow.isDanger);

      var cached = draft.seriesCache[draft.range];
      var sumKey = draft.range === "1d" ? "lim.sum1d" : (draft.range === "7d" ? "lim.sum7d" : (draft.range === "30d" ? "lim.sum30d" : "lim.sum90d"));
      var totalBytes = (cached && cached.doc && typeof cached.doc.total_bytes === "number")
        ? cached.doc.total_bytes
        : Math.round(sumGb * GB);
      chartSumEl.textContent = t(sumKey, { total: formatBytes(totalBytes, L) }) + " \u00b7 " + t("lim.sumPeak", { peak: peakFmt });
    }

    function ensureRangeSeries(rng) {
      if (draft.seriesCache[rng] || options.skipNetwork || !isRealUid) {
        return;
      }
      function unavailable() {
        if (!draft.destroyed && draft.range === rng && !draft.seriesCache[rng]) {
          safeReplaceChildren(chartSvgHost, t("lim.chartFailed"));
        }
      }
      request("GET", "/api/gw/users/" + encodeURIComponent(uid) + "/stats?range=" + encodeURIComponent(rng))
        .then(function (doc) {
          if (draft.destroyed || !doc || !Array.isArray(doc.vals)) { unavailable(); return; }
          draft.seriesCache[rng] = { unit: "bytes", doc: doc, vals: doc.vals.slice() };
          if (draft.range === rng) {
            renderAreaChartInPlace();
          }
        }, unavailable);
    }

    function syncLiveStatusOnly() {
      var st = currentDraftStatus();
      var L = currentLang();

      presetBtns.forEach(function (p) {
        p.btn.classList.toggle("is-on", !draft.inheritQuota && draft.quotaGb === p.val);
      });
      inheritBtn.hidden = !rec.quotaDefault;
      inheritBtn.textContent = t("lim.inheritQuota", { n: formatBytes(Math.round(rec.quotaDefault * GB), L) });
      inheritBtn.classList.toggle("is-on", draft.inheritQuota);
      inheritBtn.setAttribute("aria-pressed", String(draft.inheritQuota));
      foreverBtn.classList.toggle("is-on", !draft.expiresIso);

      meterResetEl.textContent = draft.period === "week" ? "" : draft.resetDay === "none"
        ? (" " + t("lim.meterResetNone"))
        : (" " + t("lim.meterResetMonth", { day: draft.resetDay }));

      meterValEl.textContent = draft.quotaGb > 0
        ? t("fmt.limMeterOf", { used: formatBytes(draft.usedGb * GB, L), quota: formatBytes(Math.round(draft.quotaGb * GB), L) })
        : t("lim.meterUnlimited", { used: formatBytes(draft.usedGb * GB, L) });
      meter.update(st);

      statusPillEl.className = "gx-chip " + (
        st.paused || (st.quotaTone === "warn" && !st.isSoonExpiry)
          ? "gx-chip--warning"
          : (st.isDanger ? "gx-chip--danger" : (st.quotaGb > 0 ? "gx-chip--success" : ""))
      );
      statusPillEl.textContent = options.dialog && st.warning && !st.paused ? st.warning : st.badgeText;

      var remLeft = formatGbNumber(st.remainingGb);
      var remQuota = formatGbNumber(draft.quotaGb);
      upInlineHintEl.textContent = draft.quotaGb > 0
        ? t("lim.upInlineRem", { left: remLeft, quota: remQuota })
        : t("lim.upInlineUnlim");

      if (rec.noMetrics) {
        meterValEl.textContent = t("lim.noMetrics");
        upInlineHintEl.textContent = "";
        statusPillEl.textContent = st.paused ? t("lim.paused") : "—";
      }
      chartSvgHost.classList.toggle("w2-area-svg--danger", st.isDanger);

      if (typeof options.onDraftChange === "function") {
        options.onDraftChange(st, draft);
      }
    }

    function applyBackToUserObj() {
      if (!user || typeof user !== "object") { return; }
      var st = currentDraftStatus();
      user.quotaGb = draft.quotaGb;
      user.usedGb = draft.usedGb;
      user.expires = draft.expiresIso;
      user.expires_date = draft.expiresIso || null;
      user.daysLeft = st.daysLeft;
      user.days_left = st.daysLeft;
      user.resetDay = draft.resetDay;
      user.reset_day = draft.resetDay === "none" ? 1 : (Number(draft.resetDay) || 1);
      user.maxIp = draft.maxIp;
      user.max_ips = draft.maxIp === "inherit" ? rec.ipsDefault : Number(draft.maxIp) || null;
      user.hwidLimit = draft.hwidLimit;
      user.hwid_limit = draft.hwidLimit > 0 ? draft.hwidLimit : null;
      user.hwids = draft.hwids.slice();
      user.note = draft.note;
      user.quota_bytes = draft.quotaGb > 0 ? Math.round(draft.quotaGb * GB) : null;
      user.used_bytes = Math.round(draft.usedGb * GB);
    }

    var csvBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-132",
      text: t("lim.btnCsv"),
      on: {
        click: function () {
          if (!uid) { return; }
          var csvUrl = resolveApiUrl("api/gw/users/" + encodeURIComponent(uid) + "/stats.csv?range=" + encodeURIComponent(draft.range));
          var a = el("a", { href: csvUrl, download: "kaskad-" + uid + "-" + draft.range + ".csv" });
          if (g.document && g.document.body) {
            g.document.body.appendChild(a);
            a.click();
            a.remove();
          }
        }
      }
    });

    var resetBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-152",
      text: t("lim.btnReset"),
      on: {
        click: function () {
          var finishReset = function (doc) {
            if (doc) {
              if (!doc.user || doc.user.id !== uid || typeof doc.used_bytes !== "number") {
                limitFailure(); return;
              }
              draft.usedGb = doc.used_bytes / GB;
              draft.paused = doc.user.enabled === false;
              rec.noMetrics = doc.metrics_db === false;
            } else draft.usedGb = 0;
            applyBackToUserObj();
            syncLiveStatusOnly();
            renderAreaChartInPlace();
            notifyToast(t("lim.resetToast"), "success");
            if (typeof options.onReset === "function") {
              options.onReset(user, currentDraftStatus());
            }
          };
          if (options.skipNetwork || !isRealUid) {
            finishReset();
            return;
          }
          resetBtn.disabled = true;
          var reset = function () {
            return request("POST", "/api/gw/users/" + encodeURIComponent(uid) + "/limits/reset", { resume: true });
          };
          (options.confirmReset ? options.confirmReset(false).then(function (ok) {
            return ok ? reset() : false;
          }) : reset()).then(function (doc) {
            resetBtn.disabled = false;
            if (doc !== false) finishReset(doc);
          }, function (err) {
            resetBtn.disabled = false;
            limitFailure(err);
          });
        }
      }
    });

    var saveBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--primary w2-btn-168",
      text: t("lim.btnSave"),
      on: {
        click: function () {
          if (quotaIn.reportValidity && !quotaIn.reportValidity()) return;
          if (expiresIn.reportValidity && !expiresIn.reportValidity()) return;
          var sent = accessValue();
          var finishSave = function (doc) {
            if (doc && options.dialog) acceptAccess(doc, sent);
            else savedAccess = sent;
            applyBackToUserObj();
            syncLiveStatusOnly();
            notifyToast(t("lim.savedToast"), "success");
            if (typeof options.onSave === "function") {
              options.onSave(user, currentDraftStatus());
            }
          };
          if (options.skipNetwork || !isRealUid) {
            finishSave();
            return;
          }
          saveBtn.disabled = true;
          request("PUT", "/api/gw/users/" + encodeURIComponent(uid) + "/limits", accessPatch()).then(function (doc) {
            saveBtn.disabled = false;
            if (options.dialog && !doc) throw Error(t("lim.writeFailed"));
            finishSave(doc);
          }).catch(function (err) {
            saveBtn.disabled = false;
            limitFailure(err);
          });
        }
      }
    });

    var drawerEl = el("div", {
      class: "w2-inline-drawer",
      "data-user-limits-drawer": uid || "user",
      on: { click: function (ev) { if (ev && ev.stopPropagation) { ev.stopPropagation(); } } }
    }, [
      el("div", { class: "w2-inline-head" }, [
        el("div", { class: "gx-meter" }, [
          el("div", { class: "gx-meter__l" }, [
            el("span", null, [options.dialog ? t("lim.meterCycle") : t("lim.meterMonth"), meterResetEl]),
            meterValEl
          ]),
          meter.el
        ]),
        statusPillEl
      ]),
      el("div", { class: "w2-inline-grid" }, [
        el("div", { class: "gx-field" }, [
          el("div", { class: "w2-inline-lblrow" }, [
            el("label", { class: "gx-field__l", text: t("lim.fQuota") }),
            el("div", { class: "w2-inline-presets" }, presetBtns.map(function (p) { return p.btn; }))
          ]),
          quotaIn, inheritBtn
        ]),
        el("div", { class: "gx-field" }, [
          el("label", { class: "gx-field__l", text: t("lim.fResetDay") }),
          resetSel
        ]),
        el("div", { class: "gx-field" }, [
          el("div", { class: "w2-inline-lblrow" }, [
            el("label", { class: "gx-field__l", text: t("lim.fExpires") }),
            el("div", { class: "w2-inline-presets" }, [extend30Btn, foreverBtn])
          ]),
          expiresIn
        ]),
        el("div", { class: "gx-field" }, [
          el("label", { class: "gx-field__l" }, [
            t("lim.fMaxIps") + " ",
            rec.activeIps ? el("span", { class: "gx-opt", text: t("lim.fMaxIpsNow", { n: rec.activeIps }) }) : null
          ]),
          maxIpSel
        ])
      ]),
      !options.dialog && el("div", { class: "gx-field", "data-hwid-section": "1" }, [
        el("div", { class: "w2-inline-lblrow" }, [
          el("label", { class: "gx-field__l", text: t("lim.fHwid") }),
          el("div", { class: "w2-inline-presets", role: "group", "aria-label": t("lim.fHwid") },
            hwidBtns.map(function (entry) { return entry.btn; }))
        ]),
        hwidStatusRow
      ]),
      scopeSectionEl,
      el("div", { class: "gx-field" }, [
        el("label", { class: "gx-field__l", text: t("lim.fNote") }),
        noteIn
      ]),
      el("div", { class: "w2-inline-chart" }, [
        el("div", { class: "w2-inline-chart__bar" }, [
          el("div", { class: "w2-inline-chart__tt" }, [
            el("div", { class: "w2-inline-chart__title", text: t("lim.chartTitle") }),
            chartMetaEl
          ]),
          el("div", { class: "gx-segwrap" }, [
            el("div", { class: "gx-seg", role: "radiogroup", "aria-label": t("lim.chartAria") }, rangeBtns)
          ])
        ]),
        chartSvgHost,
        chartSumEl
      ]),
      el("div", { class: "w2-inline-foot" }, [
        upInlineHintEl,
        el("div", { class: "w2-inline-acts" }, [
          isRealUid ? csvBtn : null,
          resetBtn,
          saveBtn
        ])
      ])
    ]);

    // The editor lives outside the re-rendered people table. Keep the same fields across tabs.
    var dialog = options.dialog;
    if (dialog) {
      var head = drawerEl.querySelector(".w2-inline-head");
      var grid = drawerEl.querySelector(".w2-inline-grid");
      var chart = drawerEl.querySelector(".w2-inline-chart");
      chartMetaEl.hidden = true;
      var bindings = hwidManager(uid, options, request);
      var note = noteIn.parentNode;
      var scopes = scopeSectionEl && el("div", { class: "kk-lim-scopes", hidden: true, tabindex: "-1" }, [scopeSectionEl]);
      if (scopes) {
        var single = scopeTargets[0];
        var linkTitle = oneDevice ? t("lim.oneDevice") : deviceOnly ? t("lim.devices") : t("lim.scopes");
        scopeValue = el("span", { class: "kk-lim-link__value" });
        openScopeBtn = el("button", { type: "button", class: "kk-lim-link", "data-lim-scope-open": "1",
          on: { click: enterScope } }, [
          el("span", { class: "kk-lim-link__title", text: linkTitle }),
          oneDevice ? el("span", { class: "kk-lim-link__name", text: single.name }) : null,
          scopeValue, g.KaskadPanel.icon("chevron-right", 16)
        ]);
        scopeBack = el("button", { type: "button", class: "ga-btn ga-btn--tertiary", text: t("lim.scopeBack"),
          "data-lim-scope-back": "1", on: { click: function () {
            if (activeScopeBar.dirty() && options.discardScope) {
              options.discardScope().then(function (ok) { if (ok && !draft.destroyed) leaveScope(); });
            } else leaveScope();
          } } });
        updateScopeLink();
      }
      var access = el("div", { class: "kk-lim-access" }, [grid, openScopeBtn, note]);
      var controls = [quotaIn, resetSel, expiresIn, maxIpSel, noteIn];
      controls.forEach(function (input) {
        var label = input.closest(".gx-field").querySelector("label");
        if (label) input.setAttribute("aria-label", label.textContent.trim());
      });
      // Pair the two fields with presets on the first line, aligned above the reset and IP selectors.
      var fields = Array.from(grid.children);
      grid.insertBefore(fields[2], fields[1]);
      [fields[0], fields[2]].forEach(function (field) {
        field.appendChild(field.querySelector(".w2-inline-presets"));
      });
      if (scopeSel) scopeSel.setAttribute("aria-label", t(deviceOnly ? "lim.oneDevice" : "pp.lim.scopeLabel"));
      safeReplaceChildren(drawerEl, head, access, scopes, bindings.node, chart);
      var tabs = options.tabs;
      var parts = [
        { id: "access", title: t("lim.tabAccess"), node: access },
        { id: "hwid", title: t("lim.hwTab"), node: bindings.node },
        { id: "traffic", title: t("lim.tabTraffic"), node: chart }
      ].filter(Boolean);
      var cancel = el("button", { type: "button", class: "ga-btn ga-btn--tertiary",
        text: t("c.cancel"), on: { click: function () { dialog.close(); } } });
      var scroll = {};
      var current = null;
      // Only load the selected device on demand. The overview omits unmetered devices.
      function updateScopeLink() {
        if (!oneDevice) {
          scopeValue.textContent = String(scopeTargets.length);
          return;
        }
        scopeValue.textContent = single.quotaBytes ? formatBytes(single.quotaBytes, currentLang()) : t("lim.notSet");
      }
      function enterScope() {
        scroll.access = dialog.body.scrollTop;
        tabs.hidden = head.hidden = access.hidden = true;
        scopes.hidden = false;
        dialog.box.dataset.limView = "scope";
        mountSelectedScope(scopeSel ? scopeSel.value : single.key, true);
        dialog.body.scrollTop = 0;
        (scopeSel || scopes).focus({ preventScroll: true });
      }
      leaveScope = function () {
        activeScopeBar.destroy();
        activeScopeBar = null;
        updateScopeLink();
        scopes.hidden = true;
        tabs.hidden = head.hidden = access.hidden = false;
        dialog.box.dataset.limView = "access";
        dialog.setFoot([upInlineHintEl, cancel, saveBtn]);
        dialog.body.scrollTop = scroll.access || 0;
        openScopeBtn.focus({ preventScroll: true });
      };
      function switchPane(part) {
        if (part === current) return;
        if (current) scroll[current.id] = dialog.body.scrollTop;
        current = part;
        dialog.box.dataset.limView = part.id;
        parts.forEach(function (item) {
          var active = item === part;
          item.node.hidden = !active;
          item.button.tabIndex = active ? 0 : -1;
          item.button.setAttribute("aria-selected", active ? "true" : "false");
        });
        head.hidden = part.id === "hwid";
        if (part.id === "hwid") {
          dialog.setFoot([cancel, bindings.save]);
          bindings.load(false);
        } else if (part.id === "traffic") {
          dialog.setFoot([resetBtn, isRealUid ? csvBtn : null]);
          renderAreaChartInPlace();
          ensureRangeSeries(draft.range);
        } else {
          dialog.setFoot([upInlineHintEl, cancel, saveBtn]);
        }
        dialog.body.scrollTop = scroll[part.id] || 0;
      }
      parts.forEach(function (part, idx) {
        var id = "lim-" + uid + "-" + part.id;
        part.node.id = id;
        part.node.setAttribute("role", "tabpanel");
        part.node.setAttribute("aria-labelledby", id + "-tab");
        part.button = el("button", { type: "button", role: "tab", id: id + "-tab", "data-lim-tab": part.id,
          "aria-controls": id, text: part.title, on: {
            click: function () { switchPane(part); },
            keydown: function (ev) {
              var next = ev.key === "ArrowRight" ? idx + 1 : ev.key === "ArrowLeft" ? idx - 1
                : ev.key === "Home" ? 0 : ev.key === "End" ? parts.length - 1 : null;
              if (next === null) return;
              ev.preventDefault();
              var target = parts[(next + parts.length) % parts.length];
              switchPane(target);
              target.button.focus({ preventScroll: true });
            }
          } });
        tabs.appendChild(part.button);
      });
      tabs.hidden = false;
      switchPane(parts[0]);
    }


    if (!options.dialog) syncHwidStatusInPlace();
    syncLiveStatusOnly();
    if (!dialog) {
      renderAreaChartInPlace();
      ensureRangeSeries(draft.range);
    }

    if (container) {
      safeReplaceChildren(container, drawerEl);
    }

    return {
      root: drawerEl,
      draft: draft,
      getStatus: currentDraftStatus,
      dirty: function () { return savedAccess !== accessValue() || !!(bindings && bindings.dirty()) || !!(activeScopeBar && activeScopeBar.dirty()); },
      destroy: function () {
        draft.destroyed = true;
        if (activeScopeBar && activeScopeBar.destroy) { activeScopeBar.destroy(); }
      }
    };
  }

  // ── Integrations Screen Controller (Outgoing Webhooks & Neutral REST API) ─

  function mount(container, opts) {
    ensureStylesheet();
    var options = opts || {};
    var request = options.fetch || apiFetch;
    var state = {
      webhooks: Array.isArray(options.webhooks) ? options.webhooks : [],
      tokens: Array.isArray(options.tokens) ? options.tokens : [],
      scopes: normalizeScopesList(options.scopes),
      webhookEvents: Array.isArray(options.webhookEvents) && options.webhookEvents.length ? options.webhookEvents : DEFAULT_EVENTS,
      destroyed: false
    };

    var root = el("div", { class: "w2-lim-root", "data-part-view": ID });
    var modalHost = el("div", { class: "w2-modal-backdrop", hidden: true });
    safeReplaceChildren(container, root, modalHost);

    var restoreFocus;
    function closeModal() {
      if (!modalHost.hidden && restoreFocus && restoreFocus.isConnected && restoreFocus.focus) restoreFocus.focus();
      restoreFocus = null;
      modalHost.hidden = true;
      safeReplaceChildren(modalHost);
    }

    function openModal(titleText, bodyKids, footKids, betweenFoot) {
      if (modalHost.hidden) restoreFocus = g.document.activeElement;
      safeReplaceChildren(modalHost);
      var dlg = el("div", {
        class: "w2-dlg-lim",
        role: "dialog",
        "aria-modal": "true",
        "aria-label": titleText
      }, [
        el("div", { class: "w2-dlg-lim__head" }, [
          el("h3", { class: "w2-dlg-lim__title", text: titleText }),
          g.KaskadPanel && g.KaskadPanel.apeButton ? g.KaskadPanel.apeButton(
            [t("lim.whModalNew"), t("lim.whModalEdit"), t("lim.whSecretOnceT")].includes(titleText) ? "webhooks" : "api") : null
        ]),
        el("div", { class: "w2-dlg-lim__body" }, bodyKids),
        el("div", { class: "w2-dlg-lim__foot" + (betweenFoot ? " w2-dlg-lim__foot--between" : "") }, footKids)
      ]);
      modalHost.appendChild(dlg);
      modalHost.hidden = false;
      if (!dlg.querySelector) return;
      var initial = dlg.querySelector("input:not([disabled]), select:not([disabled]), textarea:not([disabled])") ||
        dlg.querySelector(".w2-dlg-lim__foot button:not([disabled])");
      if (initial && initial.focus) initial.focus();
    }

    modalHost.addEventListener("click", function (ev) {
      if (ev.target === modalHost) { closeModal(); }
    });

    function onKeyDown(ev) {
      if (modalHost.hidden) return;
      if (ev.key === "Escape") { ev.preventDefault(); closeModal(); return; }
      if (ev.key !== "Tab") return;
      var items = Array.from(modalHost.querySelectorAll("input,select,textarea,button,a[href],[tabindex]"))
        .filter(function (n) { return !n.disabled && n.tabIndex >= 0 && n.getClientRects().length; });
      var i = items.indexOf(g.document.activeElement);
      if (items.length && (i < 0 || (ev.shiftKey ? i === 0 : i === items.length - 1))) {
        ev.preventDefault();
        items[ev.shiftKey ? items.length - 1 : 0].focus();
      }
    }
    if (g.addEventListener) {
      g.addEventListener("keydown", onKeyDown);
    }

    function openSecretOnceModal(titleText, secretValue, hintText) {
      openModal(titleText, [
        el("p", { class: "gx-small w2-hint-2", text: hintText }),
        el("div", { class: "w2-secret-box" }, [
          el("span", { text: secretValue }),
          el("button", {
            type: "button",
            class: "w2-copy-btn",
            title: t("lim.copied"),
            "aria-label": t("lim.copied"),
            on: { click: function () { copyText(secretValue); } }
          }, [svgIcon("copy", 13)])
        ])
      ], [
        el("button", {
          type: "button",
          class: "ga-btn ga-btn--primary w2-btn-132",
          text: t("lim.done"),
          on: { click: closeModal }
        })
      ], false);
    }

    function openWebhookModal(existing) {
      var isEdit = !!existing;
      var kindSel = el("select", { class: "gx-input" }, [
        el("option", { value: "https", text: t("lim.whKindHttps") }),
        el("option", { value: "ntfy", text: t("lim.whKindNtfy") })
      ]);
      kindSel.value = (existing && existing.kind) || "https";

      var urlIn = el("input", {
        type: "url",
        class: "gx-input",
        placeholder: t("lim.whUrlPh"),
        value: (existing && existing.url) || ""
      });
      var secIn = el("input", {
        type: "password",
        class: "gx-input",
        autocomplete: "new-password",
        placeholder: isEdit && existing.secret_masked ? existing.secret_masked : t("lim.whSecretPh")
      });
      var prioSel = el("select", { class: "gx-input" }, ["low", "default", "high", "urgent"].map(function (p) {
        return el("option", { value: p, text: p });
      }));
      prioSel.value = (existing && existing.priority) || "high";
      var priorityField = el("div", { class: "gx-field" }, [el("label", { class: "gx-field__l", text: t("lim.whPriority") }), prioSel]);
      var secretNote = el("small", { class: "gx-small", role: "status" });
      function recipientChanged() {
        return isEdit && (kindSel.value !== (existing.kind || "https") || urlIn.value.trim() !== existing.url);
      }
      function showPriority() {
        if (errBox) errBox.hidden = true;
        var ntfy = kindSel.value === "ntfy", changed = recipientChanged();
        priorityField.hidden = !ntfy;
        secIn.placeholder = !changed && isEdit && existing.secret_masked ? existing.secret_masked : t("lim.whSecretPh");
        secretNote.textContent = changed ? t(ntfy ? "lim.whSwitchNtfy" : "lim.whSwitchHttps") :
          t(isEdit ? "lim.whKeep" : ntfy ? "lim.whNewNtfy" : "lim.whNewHttps");
      }
      urlIn.addEventListener("input", showPriority);
      kindSel.addEventListener("change", showPriority);
      showPriority();

      var chosen = new Set((existing && Array.isArray(existing.events)) ? existing.events : [
        "quota.warn80", "quota.exceeded", "access.expired", "ip_limit.exceeded"
      ]);
      var evChecks = state.webhookEvents.map(function (evName) {
        var cb = el("input", { type: "checkbox", checked: chosen.has(evName) });
        cb.addEventListener("change", function () {
          if (cb.checked) { chosen.add(evName); } else { chosen.delete(evName); }
        });
        var key = EVENT_LABEL[evName];
        var label = typeof key === "string" ? t(key) : "";
        return el("label", { class: "w2-check-pill" }, [cb, el("span", {}, [
          label && label !== key ? el("span", { text: label }) : null,
          el("small", { class: "w2-event-code", text: evName })
        ])]);
      });
      var errBox = el("p", { class: "gx-small", hidden: true });

      var submitBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--primary w2-btn-132",
        text: isEdit ? t("lim.save") : t("lim.create"),
        on: {
          click: function () {
            var payload = {
              kind: kindSel.value,
              url: urlIn.value.trim(),
              priority: prioSel.value,
              events: Array.from(chosen)
            };
            if (!payload.events.length) {
              errBox.textContent = t("lim.event.choose");
              errBox.hidden = false;
              return;
            }
            if (recipientChanged() && kindSel.value === "https" && !secIn.value.trim()) {
              errBox.textContent = t("lim.whSwitchHttps");
              errBox.hidden = false;
              secIn.focus();
              return;
            }
            if (secIn.value.trim()) { payload.secret = secIn.value.trim(); }
            else if (recipientChanged()) { payload.secret = ""; }
            submitBtn.disabled = true;
            var reqP = isEdit
              ? request("PUT", "/api/gw/webhooks/" + encodeURIComponent(existing.id), payload)
              : request("POST", "/api/gw/webhooks", payload);
            reqP.then(function (res) {
              closeModal();
              refreshOverview().then(function () {
                if (res && res.secret_once) {
                  openSecretOnceModal(t("lim.whSecretOnceT"), res.secret_once, t("lim.whSecretOnceHint"));
                }
              });
            }, function (err) {
              submitBtn.disabled = false;
              errBox.textContent = String((err && err.message) || err);
              errBox.hidden = false;
            });
          }
        }
      });

      var foot = [];
      if (isEdit) {
        foot.push(el("button", {
          type: "button",
          class: "ga-btn ga-btn--danger-soft w2-btn-132",
          text: t("lim.delete"),
          on: {
            click: function () {
              request("DELETE", "/api/gw/webhooks/" + encodeURIComponent(existing.id)).then(function () {
                closeModal();
                refreshOverview();
              }, function (err) {
                errBox.textContent = String((err && err.message) || err);
                errBox.hidden = false;
              });
            }
          }
        }));
      }
      foot.push(el("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-132",
        text: t("lim.cancel"),
        on: { click: closeModal }
      }));
      foot.push(submitBtn);

      openModal(isEdit ? t("lim.whModalEdit") : t("lim.whModalNew"), [
        errBox,
        el("div", { class: "gx-field" }, [el("label", { class: "gx-field__l", text: t("lim.whKind") }), kindSel]),
        el("div", { class: "gx-field" }, [el("label", { class: "gx-field__l", text: t("lim.whUrl") }), urlIn]),
        el("div", { class: "gx-field" }, [el("label", { class: "gx-field__l", text: t("lim.whSecret") }), secIn, secretNote]),
        priorityField,
        el("div", { class: "gx-field" }, [
          el("label", { class: "gx-field__l", text: t("lim.whEvents") }),
          el("div", { class: "w2-scope-grid" }, evChecks)
        ])
      ], foot, isEdit);
    }

    function openCreateTokenModal() {
      var nameIn = el("input", {
        type: "text",
        class: "gx-input",
        maxlength: "80",
        placeholder: t("lim.tokNamePh")
      });
      var expIn = el("input", {
        type: "number",
        class: "gx-input gx-input--num",
        min: "0",
        max: "3650", step: "1", required: true,
        value: "0"
      });
      var chosen = new Set(["health:read", "metrics:read"]);
      var scopeChecks = state.scopes.map(function (sc) {
        var cb = el("input", { type: "checkbox", checked: chosen.has(sc) });
        cb.addEventListener("change", function () {
          if (cb.checked) { chosen.add(sc); } else { chosen.delete(sc); }
        });
        return el("label", { class: "w2-check-pill" }, [cb, el("span", { class: "gx-mono", text: sc })]);
      });
      var errBox = el("p", { class: "gx-small", hidden: true });
      var createBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--primary w2-btn-132",
        text: t("lim.create"),
        on: {
          click: function () {
            var days = Number(expIn.value);
            if (!String(expIn.value).trim() || !Number.isInteger(days) || days < 0 || days > 3650 ||
                (expIn.checkValidity && !expIn.checkValidity())) {
              errBox.textContent = t("lim.invalidDays"); errBox.hidden = false;
              if (expIn.reportValidity) expIn.reportValidity();
              return;
            }
            createBtn.disabled = true;
            request("POST", "/api/gw/tokens", {
              name: nameIn.value.trim(),
              scopes: Array.from(chosen),
              expires_days: days
            }).then(function (res) {
              closeModal();
              refreshOverview().then(function () {
                if (res && res.token) {
                  openSecretOnceModal(t("lim.tokOnceTitle"), res.token, t("lim.tokOnceHint"));
                }
              });
            }, function (err) {
              createBtn.disabled = false;
              errBox.textContent = String((err && err.message) || err);
              errBox.hidden = false;
            });
          }
        }
      });

      openModal(t("lim.tokModalNew"), [
        errBox,
        el("div", { class: "gx-field" }, [el("label", { class: "gx-field__l", text: t("lim.tokName") }), nameIn]),
        el("div", { class: "gx-field" }, [
          el("label", { class: "gx-field__l", text: t("lim.tokScopes") }),
          el("div", { class: "w2-scope-grid" }, scopeChecks)
        ]),
        el("div", { class: "gx-field" }, [el("label", { class: "gx-field__l", text: t("lim.tokExpDays") }), expIn])
      ], [
        el("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-132",
          text: t("lim.cancel"),
          on: { click: closeModal }
        }),
        createBtn
      ], false);
    }

    function openRevokeTokenModal(tok) {
      var error = el("p", { role: "alert", class: "gx-small", hidden: true });
      var confirmBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--danger-soft w2-btn-132",
        text: t("lim.tokRevoke"),
        on: {
          click: function () {
            confirmBtn.disabled = true;
            request("DELETE", "/api/gw/tokens/" + encodeURIComponent(tok.id)).then(function () {
              closeModal();
              notifyToast(t("lim.tokRevokedToast"), "success");
              refreshOverview();
            }, function (err) {
              confirmBtn.disabled = false;
              error.textContent = t("lim.revokeFailed") + " " + String(err && err.message || "");
              error.hidden = false;
            });
          }
        }
      });
      openModal(t("lim.tokRevoke"), [error,
        el("p", { text: t("lim.tokRevokeConfirm", { name: tok.name }) })
      ], [
        el("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-132",
          text: t("lim.cancel"),
          on: { click: closeModal }
        }),
        confirmBtn
      ], false);
    }

    // ── Equal-Height Aligned Cards: Outgoing Webhooks & Neutral REST API ────

    function buildWebhooksCard() {
      var head = el("div", { class: "gx-card__head w2-nowrap-head w2-head-52" }, [
        el("div", { class: "gx-card__lead" }, [
          el("div", { class: "gx-card__ic" }, [svgIcon("link", 20)]),
          el("div", { class: "gx-card__tt" }, [
            el("div", { class: "gx-card__titlerow" }, [
              el("h2", { class: "gx-card__title", text: t(g.innerWidth <= 960 ? "lim.whTitleBrief" : "lim.whTitle") })
            ]),
            el("div", { class: "gx-desc", title: t("lim.whDesc"), text: t(g.innerWidth <= 960 ? "lim.whDescBrief" : "lim.whDesc") })
          ])
        ]),
        el("div", { class: "gx-card__acts" }, [
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-152",
            on: { click: function () { openWebhookModal(null); } }
          }, [svgIcon("plus", 14), el("span", { text: t("lim.whAdd") })])
        ])
      ]);

      var rows;
      if (!state.webhooks.length) {
        rows = [el("p", { class: "gx-small w2-hint-2", text: t("lim.whEmpty") })];
      } else {
        var listNode = el("div", { class: "gx-list w2-list-mono w2-col-list w2-col-list--132" });
        state.webhooks.forEach(function (wh) {
          var statusChip;
          if (!wh.enabled) {
            statusChip = el("span", { class: "gx-chip w2-inline-chip", text: t("lim.whOff") });
          } else if (wh.last_error) {
            statusChip = el("span", { class: "gx-chip gx-chip--danger w2-inline-chip", text: wh.last_error });
          } else if (wh.last_status >= 200 && wh.last_status < 300) {
            statusChip = el("span", { class: "gx-chip gx-chip--success w2-inline-chip", text: wh.last_status + " OK" });
          } else {
            statusChip = el("span", { class: "gx-chip gx-chip--success w2-inline-chip", text: t("lim.whActive") });
          }
          var evText = (wh.events || []).slice(0, 3).join(", ");
          var metaText = wh.kind === "ntfy"
            ? t("lim.whMetaNtfy", { prio: wh.priority || "high", events: evText })
            : t("fmt.limWhMetaHttps", { events: evText });

          var testBtn = el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-132",
            text: t("lim.whTest"),
            on: {
              click: function () {
                testBtn.disabled = true;
                request("POST", "/api/gw/webhooks/" + encodeURIComponent(wh.id) + "/test").then(function (res) {
                  testBtn.disabled = false;
                  if (res && res.ok) {
                    notifyToast(t("lim.whTestedOk", { code: res.status || 200 }), "success");
                  } else {
                    notifyToast(t("lim.whTestedFail", { err: (res && res.error) || "failed" }), "warning");
                  }
                  refreshOverview();
                }, function (err) {
                  testBtn.disabled = false;
                  notifyToast(t("lim.whTestedFail", { err: String((err && err.message) || err) }), "warning");
                  refreshOverview();
                });
              }
            }
          });

          listNode.appendChild(el("div", { class: "gx-list__i" }, [
            el("div", { class: "gx-list__ic" + (wh.kind === "https" ? " gx-list__ic--accent" : "") }, [
              svgIcon(wh.kind === "ntfy" ? "bell" : "link", 16)
            ]),
            el("div", { class: "gx-list__b" }, [
              el("div", { class: "gx-list__t" }, [
                el("button", {
                  type: "button",
                  class: "gx-list__title gx-list__title--mono w2-title-btn",
                  title: wh.url,
                  text: wh.display_url || wh.url,
                  on: { click: function () { openWebhookModal(wh); } }
                }),
                el("button", {
                  type: "button",
                  class: "w2-copy-btn",
                  title: t("lim.whCopyAria"),
                  "aria-label": t("lim.whCopyAria"),
                  on: { click: function () { copyText(wh.url); } }
                }, [svgIcon("copy", 13)]),
                statusChip
              ]),
              el("div", { class: "gx-list__meta", title: metaText, text: metaText })
            ]),
            el("div", { class: "gx-list__btns" }, [testBtn])
          ]));
        });
        rows = [listNode];
      }

      var foot = el("div", { class: "w2-card__foot" }, [
        el("span", { class: "gx-small w2-hint-3", text: t("lim.whFootNote") })
      ]);

      return el("div", { class: "gx-card w2-card-compact", id: "lim-card-webhooks" }, [head].concat(rows, [foot]));
    }

    function buildTokensCard() {
      var head = el("div", { class: "gx-card__head w2-nowrap-head w2-head-52" }, [
        el("div", { class: "gx-card__lead" }, [
          el("div", { class: "gx-card__ic" }, [svgIcon("key", 20)]),
          el("div", { class: "gx-card__tt" }, [
            el("div", { class: "gx-card__titlerow" }, [
              el("h2", { class: "gx-card__title", text: t(g.innerWidth <= 960 ? "lim.tokTitleBrief" : "lim.tokTitle") })
            ]),
            el("div", { class: "gx-desc", title: t("lim.tokDesc"), text: t(g.innerWidth <= 960 ? "lim.tokDescBrief" : "lim.tokDesc") })
          ])
        ]),
        el("div", { class: "gx-card__acts" }, [
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--primary w2-btn-152",
            on: { click: openCreateTokenModal }
          }, [svgIcon("plus", 14), el("span", { text: t("lim.tokAdd") })])
        ])
      ]);

      var rows;
      if (!state.tokens.length) {
        rows = [el("p", { class: "gx-small w2-hint-2", text: t("lim.tokEmpty") })];
      } else {
        var listNode = el("div", { class: "gx-list w2-col-list w2-col-list--132" });
        state.tokens.forEach(function (tok) {
          var chip = tok.expired
            ? el("span", { class: "gx-chip gx-chip--danger w2-inline-chip", text: t("lim.tokExpired") })
            : el("span", { class: "gx-chip gx-chip--success w2-inline-chip", text: t("lim.tokActive") });
          var scopeSummary = (tok.scopes || []).slice(0, 2).join(" \u00b7 ");
          var usedLabel = formatRelativeAge(tok.last_used_at);
          var fullMeta = (tok.masked || "") + " \u00b7 " + (tok.scopes || []).join(" \u00b7 ") + " \u00b7 " + usedLabel;

          listNode.appendChild(el("div", { class: "gx-list__i" }, [
            el("div", { class: "gx-list__ic gx-list__ic--accent" }, [svgIcon("key", 16)]),
            el("div", { class: "gx-list__b" }, [
              el("div", { class: "gx-list__t" }, [
                el("span", { class: "gx-list__title", title: tok.name, text: tok.name }),
                chip
              ]),
              el("div", { class: "gx-list__meta", title: fullMeta }, [
                el("span", { class: "gx-mono", text: tok.masked || "ksk_v1_\u2022\u2022\u2022\u2022" }),
                " \u00b7 " + scopeSummary + " \u00b7 " + usedLabel
              ])
            ]),
            el("div", { class: "gx-list__btns" }, [
              el("button", {
                type: "button",
                class: "ga-btn ga-btn--danger-soft w2-btn-132",
                text: t("lim.tokRevoke"),
                on: { click: function () { openRevokeTokenModal(tok); } }
              })
            ])
          ]));
        });
        rows = [listNode];
      }

      var endpoint = HTTPS_PREFIX + "gw.example.net/api/v1/users/u-1a2b3c4d/limits";
      if (g.location && g.location.href && /^https?:/.test(g.location.href)) {
        endpoint = new URL(resolveApiUrl("api/v1/users/u-1a2b3c4d/limits"), g.location.href).href;
      }
      var curlText =
        'curl -sS -X PUT "' + endpoint + '" \\\n' +
        '  -H "Authorization: Bearer ksk_v1_..." \\\n' +
        '  -H "Content-Type: application/json" \\\n' +
        '  -d \'{"quota_bytes": 107374182400, "expires_at": "2027-06-01"}\'';

      var curlSpoiler = el("details", { class: "w2-curl-spoiler" }, [
        el("summary", { class: "w2-curl-summary" }, [
          el("span", { text: t("lim.tokCurlSummary") + " \u25be" }),
          el("span", { class: "w2-curl-ep", text: "PUT /api/v1/users/{id}/limits" })
        ]),
        el("div", { class: "w2-curl-body" }, [
          el("pre", { class: "w2-curl-code", text: curlText }),
          el("div", { class: "w2-curl-acts" }, [
            el("button", {
              type: "button",
              class: "w2-inline-preset",
              text: t("lim.tokCurlCopy"),
              on: { click: function () { copyText(curlText); } }
            })
          ])
        ])
      ]);

      var foot = el("div", { class: "w2-card__foot" }, [curlSpoiler]);

      return el("div", { class: "gx-card w2-card-compact", id: "lim-card-tokens" }, [head].concat(rows, [foot]));
    }

    var viewMode = (options && options.mode) || "integrations";

    function renderAll() {
      if (viewMode === "webhooks") {
        safeReplaceChildren(root, buildWebhooksCard());
        return;
      }
      if (viewMode === "tokens") {
        safeReplaceChildren(root, buildTokensCard());
        return;
      }
      var secLabel = el("div", { class: "w2-sec-label" }, [
        el("span", { text: t("lim.secTitle") }),
        el("span", { class: "gx-small", text: t("lim.secSub") })
      ]);
      var cardsGrid = el("div", { class: "w2-grid2-eq" }, [
        buildWebhooksCard(),
        buildTokensCard()
      ]);
      safeReplaceChildren(root, options.mode === "integrations" ? null : secLabel, cardsGrid);
    }

    var requestId = 0;
    function refreshOverview() {
      var pendingId = ++requestId;
      if (options.skipNetwork) {
        renderAll();
        return Promise.resolve(state);
      }
      safeReplaceChildren(root, el("p", { role: "status", text: t("lim.loadingAccess") }));
      function failed(err) {
        if (!state.destroyed && requestId === pendingId) {
          safeReplaceChildren(root, el("p", { role: "alert", text: t("lim.failedAccess") + " " +
            String(err && err.message || "") }), el("button", { type: "button", class: "ga-btn ga-btn--tertiary",
            text: t("lim.retryLoad"), on: { click: refreshOverview } }));
        }
        return state;
      }
      return request("GET", "/api/gw/limits").then(function (doc) {
        if (state.destroyed || requestId !== pendingId) return state;
        if (!doc || !Array.isArray(doc.webhooks) || !Array.isArray(doc.tokens)) return failed();
        state.webhooks = Array.isArray(doc.webhooks) ? doc.webhooks : [];
        state.tokens = Array.isArray(doc.tokens) ? doc.tokens : [];
        if (Array.isArray(doc.scopes) && doc.scopes.length) { state.scopes = normalizeScopesList(doc.scopes); }
        if (Array.isArray(doc.webhook_events) && doc.webhook_events.length) {
          state.webhookEvents = doc.webhook_events;
        }
        renderAll();
        return state;
      }, failed);
    }

    refreshOverview();

    return {
      root: root,
      state: state,
      refresh: refreshOverview,
      destroy: function () {
        state.destroyed = true;
        closeModal();
        if (g.removeEventListener) {
          g.removeEventListener("keydown", onKeyDown);
        }
      }
    };
  }

  var LIMITS_UI = {
    renderUserInlineDrawer: renderUserInlineDrawer,
    renderScopeQuotaBar: renderScopeQuotaBar,
    computeUserLimitStatus: computeUserLimitStatus
  };

  var API = {
    id: ID,
    mount: mount,
    build: function (box, opts) { return mount(box, opts); },
    phone: function (box, opts) { return mount(box, opts); },
    head: function () { return { crumb: [t("lim.crumbSettings")], title: t("lim.secTitle") }; },
    phoneHead: function () { return { title: t("lim.secTitle") }; },
    renderUserInlineDrawer: renderUserInlineDrawer,
    renderScopeQuotaBar: renderScopeQuotaBar,
    computeUserLimitStatus: computeUserLimitStatus,
    pure: {
      formatBytes: formatBytes,
      parseQuotaInput: parseQuotaInput,
      shortenPagePath: shortenPagePath,
      formatDateInput: formatDateInput,
      formatRelativeAge: formatRelativeAge,
      buildSparkGraphModel: buildSparkGraphModel,
      resolveApiUrl: resolveApiUrl,
      computeCalendarDaysLeft: computeCalendarDaysLeft,
      computeUserLimitStatus: computeUserLimitStatus
    }
  };

  g.KaskadLimitsUI = LIMITS_UI;
  g.KaskadLimitsApi = API;
  if (g.KaskadPanel && typeof g.KaskadPanel.part === "function") {
    try { g.KaskadPanel.part(ID, API); } catch (e) { /* registered once PART_NAMES includes limits-api */ }
  }
})(typeof window !== "undefined" ? window : globalThis);
