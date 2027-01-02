/* Kaskad 3.4 · Wave 2 Stream 2B ([q35] + [q37]) — Custom Decoy Site (Catalog | GitHub | .zip),
   Real-Time GitHub Catalog Liveness Filter, Commit-SHA Pinning, 3-Layer Sandbox Anti-Tampering Scanner,
   Full-Screen Viewport-Centered Preview Modal & site.ops.check Integrity Guard.
   1:1 match to k3/design/wave2-stitch-34/04-site-github-guard.html, 100% CSP-clean (zero inline styles). */
"use strict";

(() => {
  const K = typeof window !== "undefined" ? window.KaskadPanel : null;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const TAB_ORDER = ["catalog", "github", "zip"];

  const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
  const arr = (x) => (Array.isArray(x) ? x : []);
  const str = (x) => (x === undefined || x === null ? "" : String(x));

  function t(key, vars) {
    if (K && typeof K.t === "function") {
      return K.t(key, vars);
    }
    const lang = (typeof document !== "undefined" && document.documentElement && document.documentElement.lang === "en") ? "en" : "ru";
    const enBag = (typeof window !== "undefined" && window.KASKAD_I18N_ADD_EN && window.KASKAD_I18N_ADD_EN["site-guard"]) || {};
    const ruBag = (typeof window !== "undefined" && window.KASKAD_I18N_ADD && window.KASKAD_I18N_ADD["site-guard"]) || {};
    const raw = (lang === "en" && enBag[key] !== undefined) ? enBag[key] : (ruBag[key] !== undefined ? ruBag[key] : key);
    if (!isObj(vars)) return raw;
    return raw.replace(/\{([A-Za-z0-9_]+)\}/g, (_m, k) => (vars[k] !== undefined && vars[k] !== null ? String(vars[k]) : ""));
  }

  function qs(params) {
    if (K && typeof K.qs === "function") return K.qs(params);
    if (!isObj(params)) return "";
    const parts = [];
    for (const k of Object.keys(params)) {
      const v = params[k];
      if (v === undefined || v === null || v === "") continue;
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(String(v)));
    }
    return parts.length ? "?" + parts.join("&") : "";
  }

  function apiBaseUrl(path) {
    if (K && typeof K.apiUrl === "function") return K.apiUrl(path);
    const clean = str(path).replace(/^\/+/, "");
    if (typeof location !== "undefined" && location && typeof location.pathname === "string") {
      const base = location.pathname.replace(/[^/]*$/, "") || "/";
      return base + clean;
    }
    return clean;
  }

  async function apiReq(method, path, body) {
    if (K && typeof K.req === "function") return K.req(method, path, body);
    if (K && typeof K.request === "function") return K.request(method, path, body);
    const ac = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ac ? setTimeout(() => ac.abort(), 20000) : null;
    const opts = {
      method,
      credentials: "same-origin",
      headers: { "X-Kaskad-Admin": "1" },
      signal: ac ? ac.signal : undefined
    };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    try {
      const resp = await fetch(apiBaseUrl(path), opts);
      const doc = await resp.json();
      if (!resp.ok || (isObj(doc) && doc.ok === false)) {
        const err = new Error((isObj(doc) && (doc.error || doc.text)) || ("HTTP " + resp.status));
        err.status = resp.status;
        err.data = doc;
        throw err;
      }
      return doc;
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error((K && typeof K.t === "function" && K.t("err.timeout")) || "Request timed out");
      }
      throw err;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function uploadZipBytes(file) {
    const fname = (file && file.name) ? String(file.name) : ("archive" + ".zip");
    if (K && typeof K.uploadStream === "function") {
      return K.uploadStream("/api/site/staging/zip" + qs({ name: fname }), file);
    }
    if (typeof fetch !== "function") {
      return apiReq("POST", "/api/site/staging/zip", {});
    }
    const url = apiBaseUrl("/api/site/staging/zip" + qs({ name: fname }));
    const ac = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ac ? setTimeout(() => ac.abort(), 120000) : null;
    try {
      const resp = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        signal: ac ? ac.signal : undefined,
        headers: {
          "X-Kaskad-Admin": "1",
          "Content-Type": "application/zip",
          "X-File-Name": encodeURIComponent(fname)
        },
        body: file
      });
      const doc = await resp.json();
      if (!resp.ok || (isObj(doc) && doc.ok === false)) {
        const err = new Error((isObj(doc) && (doc.error || doc.text)) || ("HTTP " + resp.status));
        err.status = resp.status;
        err.data = doc;
        throw err;
      }
      return doc;
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error((K && typeof K.t === "function" && K.t("err.timeout")) || "Request timed out");
      }
      throw err;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function makeEl(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (isObj(attrs)) {
      for (const k of Object.keys(attrs)) {
        const v = attrs[k];
        if (v === undefined || v === null || v === false) continue;
        if (k === "class" || k === "className") node.className = String(v);
        else if (k === "hidden") node.hidden = Boolean(v);
        else if (k === "disabled") node.disabled = Boolean(v);
        else if (k === "value") node.value = String(v);
        else if (k === "srcdoc") { node.srcdoc = String(v); node.setAttribute("srcdoc", String(v)); }
        else if (k === "dataset" && isObj(v)) {
          for (const dk of Object.keys(v)) {
            if (v[dk] !== undefined && v[dk] !== null) node.dataset[dk] = String(v[dk]);
          }
        } else if (k.startsWith("on") && typeof v === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (v === true) {
          node.setAttribute(k, "");
        } else {
          node.setAttribute(k, String(v));
        }
      }
    }
    const appendChild = (ch) => {
      if (ch === undefined || ch === null || ch === false) return;
      if (Array.isArray(ch)) {
        ch.forEach(appendChild);
      } else if (typeof ch === "string" || typeof ch === "number") {
        node.appendChild(document.createTextNode(String(ch)));
      } else {
        node.appendChild(ch);
      }
    };
    children.forEach(appendChild);
    return node;
  }

  function svgIcon(kind, size) {
    const px = String(size || 16);
    const wrap = makeEl("span", { class: "gi", "aria-hidden": "true" });
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("width", px);
    svg.setAttribute("height", px);
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");

    const addPath = (d, extra) => {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      if (isObj(extra)) {
        for (const ek of Object.keys(extra)) p.setAttribute(ek, extra[ek]);
      }
      svg.appendChild(p);
    };

    if (kind === "expand") {
      svg.setAttribute("fill", "none");
      svg.setAttribute("stroke", "currentColor");
      svg.setAttribute("stroke-width", "1.5");
      svg.setAttribute("stroke-linecap", "round");
      svg.setAttribute("stroke-linejoin", "round");
      addPath("M9.5 2.5h4v4M13.5 2.5 9 7M6.5 13.5h-4v-4M2.5 13.5 7 9");
    } else if (kind === "zip") {
      svg.setAttribute("fill", "none");
      svg.setAttribute("stroke", "currentColor");
      svg.setAttribute("stroke-width", "1.5");
      svg.setAttribute("stroke-linecap", "round");
      svg.setAttribute("stroke-linejoin", "round");
      addPath("M2.5 5h11v8.5h-11z");
      addPath("M2 2.5h12V5H2z");
      addPath("M6.5 8h3");
    } else if (kind === "shield") {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "m3.003 4.702l4.22-2.025a1.8 1.8 0 0 1 1.554 0l4.22 2.025a.89.89 0 0 1 .503.8V6a8.55 8.55 0 0 1-3.941 7.201l-.986.631a1.06 1.06 0 0 1-1.146 0l-.986-.63A8.55 8.55 0 0 1 2.5 6v-.498c0-.341.196-.652.503-.8m3.57-3.377L2.354 3.35A2.39 2.39 0 0 0 1 5.502V6a10.05 10.05 0 0 0 4.632 8.465l.986.63a2.56 2.56 0 0 0 2.764 0l.986-.63A10.05 10.05 0 0 0 15 6v-.498c0-.918-.526-1.755-1.354-2.152l-4.22-2.025a3.3 3.3 0 0 0-2.852 0M11.1 6.45a.75.75 0 1 0-1.2-.9L7.419 8.858L6.03 7.47a.75.75 0 0 0-1.06 1.06l2 2a.75.75 0 0 0 1.13-.08z",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    } else if (kind === "check") {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "M13.488 3.43a.75.75 0 0 1 .081 1.058l-6 7a.75.75 0 0 1-1.1.042l-3.5-3.5A.75.75 0 0 1 4.03 6.97l2.928 2.927l5.473-6.385a.75.75 0 0 1 1.057-.081",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    } else if (kind === "warn") {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "M7.134 2.994L2.217 11.5a1 1 0 0 0 .866 1.5h9.834a1 1 0 0 0 .866-1.5L8.866 2.993a1 1 0 0 0-1.732 0m3.03-.75c-.962-1.665-3.366-1.665-4.329 0L.918 10.749c-.963 1.666.24 3.751 2.165 3.751h9.834c1.925 0 3.128-2.085 2.164-3.751zM8 5a.75.75 0 0 1 .75.75v2a.75.75 0 0 1-1.5 0v-2A.75.75 0 0 1 8 5m1 5.75a1 1 0 1 1-2 0a1 1 0 0 1 2 0",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    } else if (kind === "close") {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "M3.47 3.47a.75.75 0 0 1 1.06 0L8 6.94l3.47-3.47a.75.75 0 1 1 1.06 1.06L9.06 8l3.47 3.47a.75.75 0 1 1-1.06 1.06L8 9.06l-3.47 3.47a.75.75 0 0 1-1.06-1.06L6.94 8L3.47 4.53a.75.75 0 0 1 0-1.06",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    } else if (kind === "desktop") {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "M12 3H4a1.5 1.5 0 0 0-1.5 1.5v4A1.5 1.5 0 0 0 4 10h8a1.5 1.5 0 0 0 1.5-1.5v-4A1.5 1.5 0 0 0 12 3M4 1.5a3 3 0 0 0-3 3v4a3 3 0 0 0 3 3h3.25V13h-2.5a.75.75 0 0 0 0 1.5h6.5a.75.75 0 0 0 0-1.5h-2.5v-1.5H12a3 3 0 0 0 3-3v-4a3 3 0 0 0-3-3z",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    } else if (kind === "mobile") {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "M12 3.5v9a1.5 1.5 0 0 1-1.5 1.5h-5A1.5 1.5 0 0 1 4 12.5v-9A1.5 1.5 0 0 1 5.5 2h5A1.5 1.5 0 0 1 12 3.5m-1.5-3a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3h-5a3 3 0 0 1-3-3v-9a3 3 0 0 1 3-3zM6.25 11a.75.75 0 0 0 0 1.5h3.5a.75.75 0 0 0 0-1.5z",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    } else {
      svg.setAttribute("fill", "currentColor");
      addPath(
        "M9.208 12.346c-.485 1-.953 1.154-1.208 1.154s-.723-.154-1.208-1.154c-.372-.768-.647-1.858-.749-3.187a21 21 0 0 0 3.914 0c-.102 1.329-.377 2.419-.75 3.187m.788-4.699C9.358 7.714 8.69 7.75 8 7.75s-1.358-.036-1.996-.103c.037-1.696.343-3.075.788-3.993C7.277 2.654 7.745 2.5 8 2.5s.723.154 1.208 1.154c.445.918.75 2.297.788 3.993m1.478 1.306c-.085 1.516-.375 2.848-.836 3.874a5.5 5.5 0 0 0 2.843-4.364c-.621.199-1.295.364-2.007.49m1.918-2.043c-.572.204-1.21.379-1.901.514-.056-1.671-.354-3.14-.853-4.251a5.5 5.5 0 0 1 2.754 3.737m-8.883.514c.056-1.671.354-3.14.853-4.251A5.5 5.5 0 0 0 2.608 6.91c.572.204 1.21.379 1.901.514M2.52 8.463a5.5 5.5 0 0 0 2.843 4.364c-.46-1.026-.75-2.358-.836-3.874a15.5 15.5 0 0 1-2.007-.49M15 8A7 7 0 1 0 1 8a7 7 0 0 0 14 0",
        { "fill-rule": "evenodd", "clip-rule": "evenodd" }
      );
    }
    wrap.appendChild(svg);
    return wrap;
  }

  // ── Pure view-model helpers (unit-tested in Node.js) ─────────────────────

  function tabIndex(tabKey) {
    const idx = TAB_ORDER.indexOf(str(tabKey));
    return idx >= 0 ? idx : 1;
  }

  function shortSha(sha, len) {
    const n = len || 7;
    const s = str(sha).trim().toLowerCase();
    return /^[0-9a-f]{7,40}$/.test(s) ? s.slice(0, n) : "";
  }

  function repoSlugOf(urlOrSlug) {
    const raw = str(urlOrSlug).trim();
    const m = raw.match(/^(?:https?:\/\/)?github\.com\/([^/]+\/[^/#?]+)/i);
    return m ? m[1].replace(/\.git$/i, "") : (raw || "custom");
  }

  function formatDateRu(iso) {
    const m = str(iso).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return str(iso);
    return m[3] + "." + m[2] + "." + m[1];
  }

  function buildPreviewUrl(staging) {
    if (!isObj(staging) || !shortSha(staging.commit_sha)) return "";
    if (staging.mock_preview === true) return "about:blank";
    const ptok = str(staging.ptok || staging.preview_token).trim();
    if (/^[A-Za-z0-9_-]{16,128}$/.test(ptok)) {
      return apiBaseUrl("/api/site/staging/preview/" + ptok + "/index.html");
    }
    return apiBaseUrl("/api/site/staging/preview/index.html") + qs({ sha: shortSha(staging.commit_sha, 12) });
  }

  function isCatalogItemAlive(item) {
    if (!isObj(item)) return false;
    if (item.alive === false || item.reachable === false || item.dead === true) return false;
    const st = str(item.status || item.liveness || item.state || (isObj(item.health) && item.health.state)).trim().toLowerCase();
    if (st === "gone" || st === "dead" || st === "unreachable" || st === "404" || st === "offline") return false;
    if (isObj(item.health) && item.health.alive === false) return false;
    return true;
  }

  function escHtml(s) {
    return str(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function buildPreviewSrcdoc(staging, item) {
    if (!isObj(staging)) return "";
    if (typeof staging.srcdoc === "string" && staging.srcdoc) return staging.srcdoc;
    if (typeof staging.html_preview === "string" && staging.html_preview) return staging.html_preview;
    const mockHtml = typeof staging.mock_html === "string" ? staging.mock_html : "";
    if (!mockHtml) return "";
    if (!isObj(item) || !item.name) return mockHtml;
    const title = escHtml(item.name);
    const desc = escHtml(item.description || repoSlugOf(item.repo || item.id));
    const repo = escHtml(repoSlugOf(item.repo || item.author || item.id));
    const sha = escHtml(shortSha(staging.commit_sha) || "live");
    return "<!doctype html><html><head><meta charset=\"utf-8\"><title>" + title + "</title></head>" +
      "<body bgcolor=\"#0e131d\" text=\"#f1f5f9\" leftmargin=\"0\" topmargin=\"0\" marginwidth=\"0\" marginheight=\"0\">" +
      "<svg xmlns=\"" + SVG_NS + "\" viewBox=\"0 0 960 540\" width=\"100%\" role=\"img\" aria-label=\"" + title + "\">" +
      "<rect width=\"960\" height=\"540\" fill=\"#0e131d\"/>" +
      "<circle cx=\"800\" cy=\"90\" r=\"210\" fill=\"#153048\" fill-opacity=\"0.45\"/>" +
      "<rect x=\"40\" y=\"24\" width=\"880\" height=\"48\" rx=\"12\" fill=\"#151d2c\" stroke=\"#26334d\"/>" +
      "<rect x=\"58\" y=\"36\" width=\"24\" height=\"24\" rx=\"6\" fill=\"#2dd4bf\"/>" +
      "<text x=\"94\" y=\"53\" fill=\"#f8fafc\" font-family=\"system-ui,-apple-system,sans-serif\" font-size=\"15\" font-weight=\"700\">" + title + "</text>" +
      "<text x=\"680\" y=\"52\" fill=\"#94a3b8\" font-family=\"ui-monospace,Menlo,monospace\" font-size=\"12\">" + repo + " · " + sha + "</text>" +
      "<text x=\"60\" y=\"174\" fill=\"#f8fafc\" font-family=\"system-ui,-apple-system,sans-serif\" font-size=\"32\" font-weight=\"700\">" + title + "</text>" +
      "<text x=\"60\" y=\"214\" fill=\"#94a3b8\" font-family=\"system-ui,-apple-system,sans-serif\" font-size=\"15\">" + desc + "</text>" +
      "<rect x=\"60\" y=\"248\" width=\"168\" height=\"38\" rx=\"10\" fill=\"#2dd4bf\"/>" +
      "<text x=\"144\" y=\"272\" text-anchor=\"middle\" fill=\"#06201d\" font-family=\"system-ui,-apple-system,sans-serif\" font-size=\"13\" font-weight=\"700\">200 OK · Static</text>" +
      "<rect x=\"60\" y=\"322\" width=\"264\" height=\"156\" rx=\"14\" fill=\"#151d2c\" stroke=\"#26334d\"/>" +
      "<rect x=\"348\" y=\"322\" width=\"264\" height=\"156\" rx=\"14\" fill=\"#151d2c\" stroke=\"#26334d\"/>" +
      "<rect x=\"636\" y=\"322\" width=\"264\" height=\"156\" rx=\"14\" fill=\"#151d2c\" stroke=\"#26334d\"/>" +
      "</svg></body></html>";
  }

  function describeCatalogRow(item) {
    const it = isObj(item) ? item : {};
    const drift = Boolean(it.commit_changed);
    const vsha = shortSha(it.verified_sha, 4);
    const lsha = shortSha(it.live_sha, 7);
    const lsha4 = shortSha(it.live_sha, 4);
    const repo = repoSlugOf(it.repo || it.author || it.id);
    return {
      id: str(it.id),
      title: str(it.name || it.id),
      repo,
      commitChanged: drift,
      shaLabel: drift ? ((vsha || "—") + " → " + (lsha4 || "new")) : (lsha || shortSha(it.verified_sha, 7) || "live"),
      shaTone: drift ? "w2-mono-pill--warn" : "w2-mono-pill--ok",
      statusText: drift ? t("sg.catStatusDrift") : t("sg.catStatusAlive"),
      statusTone: drift ? "gx-chip--warning" : "gx-chip--success",
      actionText: drift ? t("sg.catPreviewNewBtn") : t("sg.catInstallBtn"),
      metaText: drift ? t("sg.catDriftMeta", { repo: repo }) : t("sg.catLiveMeta", { repo: repo }),
      liveSha: str(it.live_sha || ""),
      repoUrl: str(it.repo || "")
    };
  }

  function describeScanRows(staging) {
    if (!isObj(staging) || !isObj(staging.scan)) {
      return [
        { key: "code_xss", title: t("sg.l1Title"), text: t("sg.l1Clean"), sub: t("sg.idleSummary"), badge: t("sg.badgeIdle"), tone: "gx-chip--tag", ok: false },
        { key: "ads_trackers", title: t("sg.l2Title"), text: t("sg.l2Clean"), sub: t("sg.l2Sub"), badge: t("sg.badgeIdle"), tone: "gx-chip--tag", ok: false },
        { key: "stopwords", title: t("sg.l3Title"), text: t("sg.l3Clean"), sub: t("sg.l3Sub"), badge: t("sg.badgeIdle"), tone: "gx-chip--tag", ok: false },
        { key: "site_ops_check", title: t("fmt.sgOpsTitle"), text: t("sg.opsClean"), sub: t("sg.opsSub"), badge: t("sg.badgeIdle"), tone: "gx-chip--tag", ok: false }
      ];
    }
    const scan = staging.scan;
    const layers = isObj(scan.layers) ? scan.layers : {};
    const l1 = isObj(layers.code_xss) ? layers.code_xss : { ok: false, count: 0 };
    const l2 = isObj(layers.ads_trackers) ? layers.ads_trackers : { ok: false, count: 0 };
    const l3 = isObj(layers.stopwords) ? layers.stopwords : { ok: false, count: 0 };
    const l4 = isObj(layers.site_ops_check) ? layers.site_ops_check : (isObj(scan.ops_check) ? scan.ops_check : { ok: false });
    const kb = Math.max(1, Math.round((Number(staging.extracted_bytes || scan.bytes || 0)) / 1024));
    const formats = arr(staging.formats || scan.formats).join(", ") || "HTML";
    const files = Number(staging.file_count || scan.files || 0);

    return [
      {
        key: "code_xss",
        title: t("sg.l1Title"),
        text: l1.ok ? t("sg.l1Clean") : t("sg.l1Dirty", { n: l1.count || 1 }),
        sub: t("sg.l1Sub", { files: files, formats: formats, kb: kb }),
        badge: l1.ok ? t("sg.badgeClean") : t("sg.badgeBlocked"),
        tone: l1.ok ? "gx-chip--success" : "gx-chip--danger",
        ok: Boolean(l1.ok)
      },
      {
        key: "ads_trackers",
        title: t("sg.l2Title"),
        text: l2.ok ? t("sg.l2Clean") : t("sg.l2Dirty", { n: l2.count || 1 }),
        sub: t("sg.l2Sub"),
        badge: l2.ok ? t("sg.badgeClean") : t("sg.badgeBlocked"),
        tone: l2.ok ? "gx-chip--success" : "gx-chip--danger",
        ok: Boolean(l2.ok)
      },
      {
        key: "stopwords",
        title: t("sg.l3Title"),
        text: l3.ok ? t("sg.l3Clean") : t("sg.l3Dirty", { n: l3.count || 1 }),
        sub: t("sg.l3Sub"),
        badge: l3.ok ? t("sg.badgeClean") : t("sg.badgeBlocked"),
        tone: l3.ok ? "gx-chip--success" : "gx-chip--danger",
        ok: Boolean(l3.ok)
      },
      {
        key: "site_ops_check",
        title: t("fmt.sgOpsTitle"),
        text: l4.ok ? t("sg.opsClean") : t("sg.opsDirty"),
        sub: t("sg.opsSub"),
        badge: l4.ok ? t("sg.badgeReady") : t("sg.badgeBlocked"),
        tone: l4.ok ? "gx-chip--success" : "gx-chip--danger",
        ok: Boolean(l4.ok)
      }
    ];
  }

  const TOAST_TONES = {
    ok: "success",
    success: "success",
    bad: "danger",
    danger: "danger",
    warn: "warning",
    warning: "warning",
    info: "info"
  };
  const TOAST_SHORT = {
    danger: "bad",
    warning: "warn",
    success: "ok",
    info: "ok"
  };

  function toast(msg, kindOrOpts) {
    if (!K || typeof K.toast !== "function") return;
    const raw = isObj(kindOrOpts) ? str(kindOrOpts.kind) : str(kindOrOpts);
    const tone = TOAST_TONES[raw] || "success";
    if (K.toast.length === 2) {
      K.toast(str(msg), { kind: TOAST_SHORT[tone] || "ok" });
    } else {
      K.toast(str(msg), "", tone);
    }
  }

  // ── Stateful Component Mount ─────────────────────────────────────────────

  function createController(mountEl, initialSiteDoc) {
    const st = {
      tab: "github",
      siteDoc: isObj(initialSiteDoc) ? initialSiteDoc : {},
      staging: (isObj(initialSiteDoc) && isObj(initialSiteDoc.site) && isObj(initialSiteDoc.site.guard))
        ? initialSiteDoc.site.guard.staging
        : null,
      ghUrl: "",
      secInput: str(initialSiteDoc && initialSiteDoc.secondary_domain),
      categories: [],
      catCategory: "",
      catQuery: "",
      catalogDoc: null,
      previewItem: null,
      busy: false,
      modalOpen: false,
      modalVp: "desktop",
      reportOpen: false
    };

    if (isObj(st.staging) && st.staging.repo_url) {
      st.ghUrl = st.staging.repo_url;
    }

    async function refreshStatus() {
      const doc = await apiReq("GET", "/api/site");
      st.siteDoc = doc;
      st.secInput = str(doc.secondary_domain);
      const guard = isObj(doc.site) && isObj(doc.site.guard) ? doc.site.guard : {};
      if (guard.staging !== undefined) {
        st.staging = guard.staging;
      } else {
        const sdoc = await apiReq("GET", "/api/site/staging");
        st.staging = sdoc.staging || null;
      }
      if (isObj(st.staging) && st.staging.repo_url) {
        st.ghUrl = st.staging.repo_url;
      }
      draw();
    }

    async function loadLiveCatalog(force) {
      if (!st.categories.length) {
        try {
          const cdoc = await apiReq("GET", "/api/site/categories");
          st.categories = arr(cdoc.categories);
        } catch (_e) {
          st.categories = [];
        }
      }
      const q = {
        live: 1,
        page: 1,
        category: st.catCategory || undefined,
        query: st.catQuery || undefined,
        force: force ? 1 : undefined
      };
      st.catalogDoc = await apiReq("GET", "/api/site/templates" + qs(q));
      draw();
    }

    async function runAction(fn) {
      if (st.busy) return;
      st.busy = true;
      draw();
      try {
        await fn();
      } catch (e) {
        toast(str(e && e.message ? e.message : e), { kind: "bad" });
      } finally {
        st.busy = false;
        draw();
      }
    }

    function onSwitchTab(nextTab) {
      if (!TAB_ORDER.includes(nextTab)) return;
      st.tab = nextTab;
      draw();
      if (nextTab === "catalog" && !st.catalogDoc) {
        runAction(() => loadLiveCatalog(false));
      }
    }

    function onToggleWww() {
      const next = !Boolean(st.siteDoc.www_redirect);
      runAction(async () => {
        const res = await apiReq("PUT", "/api/site/www", { on: next });
        if (isObj(res.site)) st.siteDoc = res.site;
        else st.siteDoc.www_redirect = next;
        toast(next ? t("sg.toastWwwOn") : t("sg.toastWwwOff"), { kind: "ok" });
      });
    }

    function onSaveSecondary(clearIt) {
      const val = clearIt ? "" : str(st.secInput).trim();
      runAction(async () => {
        const res = await apiReq("PUT", "/api/site/secondary-domain", { domain: val });
        if (isObj(res.site)) st.siteDoc = res.site;
        st.secInput = str(res.secondary_domain);
        toast(t("sg.toastSecSaved"), { kind: "ok" });
      });
    }

    function onCheckDns() {
      runAction(async () => {
        const dns = await apiReq("POST", "/api/site/dns", { wait: 0 });
        st.siteDoc.dns = dns;
        toast(t("sg.toastDnsChecked"), { kind: "ok" });
      });
    }

    function onCheckLiveSite() {
      runAction(async () => {
        const chk = await apiReq("POST", "/api/site/check");
        if (!isObj(st.siteDoc.site)) st.siteDoc.site = {};
        st.siteDoc.site.check = chk;
        if (chk.ok) toast(t("sg.toastCheckOk"), { kind: "ok" });
        else toast(str(chk.why || chk.verdict), { kind: "bad" });
      });
    }

    function onRollback() {
      runAction(async () => {
        const res = await apiReq("POST", "/api/site/rollback");
        if (isObj(res.site)) st.siteDoc = res.site;
        toast(t("sg.toastRolledBack"), { kind: "ok" });
      });
    }

    function onStageGithub(url, commitSha, templateId, openModalAfter) {
      runAction(async () => {
        const res = await apiReq("POST", "/api/site/staging/github", {
          url: str(url).trim(),
          commit_sha: commitSha || undefined,
          template_id: templateId || undefined
        });
        st.staging = res.staging || null;
        st.previewItem = null;
        if (isObj(st.staging) && st.staging.repo_url) st.ghUrl = st.staging.repo_url;
        st.tab = "github";
        if (openModalAfter && isObj(st.staging)) {
          st.modalOpen = true;
        }
      });
    }

    function onPreviewCatalogItem(item) {
      if (!isCatalogItemAlive(item)) return;
      const row = describeCatalogRow(item);
      runAction(async () => {
        const res = await apiReq("POST", "/api/site/staging/github", {
          url: str(row.repoUrl || row.repo).trim(),
          commit_sha: row.liveSha || undefined,
          template_id: row.id || undefined
        });
        st.staging = res.staging || null;
        st.previewItem = item;
        if (isObj(st.staging) && st.staging.repo_url) st.ghUrl = st.staging.repo_url;
        if (isObj(st.staging)) {
          st.modalOpen = true;
        }
      });
    }

    function onZipSelected(file) {
      if (!file) return;
      runAction(async () => {
        const res = await uploadZipBytes(file);
        st.staging = res.staging || null;
        st.previewItem = null;
        st.tab = "zip";
      });
    }

    function onClearStaging() {
      runAction(async () => {
        await apiReq("DELETE", "/api/site/staging");
        st.staging = null;
        st.previewItem = null;
        st.modalOpen = false;
        toast(t("sg.toastCleared"), { kind: "ok" });
      });
    }

    function onApplyStaging() {
      if (!isObj(st.staging) || !isObj(st.staging.scan) || !st.staging.scan.ok) return;
      const sha = st.staging.commit_sha;
      runAction(async () => {
        const res = await apiReq("POST", "/api/site/staging/apply", {
          confirm_sha: sha,
          activate: false
        });
        st.staging = null;
        st.previewItem = null;
        st.modalOpen = false;
        if (isObj(res.site)) st.siteDoc = res.site;
        toast(t("sg.toastPromoted", { sha: shortSha(sha) }), { kind: "ok" });
      });
    }

    function onInstallCatalogItem(item) {
      if (!isCatalogItemAlive(item)) return;
      const row = describeCatalogRow(item);
      if (row.commitChanged) {
        onPreviewCatalogItem(item);
        return;
      }
      runAction(async () => {
        try {
          await apiReq("POST", "/api/site/template", { id: row.id });
          await refreshStatus();
          toast(t("sg.toastPromoted", { sha: row.shaLabel }), { kind: "ok" });
        } catch (e) {
          if (e && e.status === 409 && isObj(e.data) && e.data.reason === "preview_required") {
            const res = await apiReq("POST", "/api/site/staging/github", {
              url: row.repoUrl,
              commit_sha: e.data.live_sha || row.liveSha || undefined,
              template_id: row.id
            });
            st.staging = res.staging || null;
            st.previewItem = item;
            st.modalOpen = true;
            return;
          }
          throw e;
        }
      });
    }

    function renderDomainCard() {
      const d = str(st.siteDoc.domain_unicode || st.siteDoc.domain);
      const cert = isObj(st.siteDoc.cert) ? st.siteDoc.cert : null;
      const siteSub = isObj(st.siteDoc.site) ? st.siteDoc.site : {};
      const p443 = isObj(siteSub.port443) ? siteSub.port443 : {};
      const guard = isObj(siteSub.guard) ? siteSub.guard : {};
      const checkDoc = isObj(siteSub.check) ? siteSub.check : {};
      const hasBackup = Boolean(guard.backup);

      let certChip;
      if (cert && cert.kind === "letsencrypt") {
        certChip = makeEl("span", { class: "gx-chip gx-chip--success" }, t("sg.certLe", { date: formatDateRu(cert.not_after) }));
      } else if (cert) {
        certChip = makeEl("span", { class: "gx-chip gx-chip--warning" }, t("sg.certSelf"));
      } else {
        certChip = makeEl("span", { class: "gx-chip gx-chip--tag" }, t("sg.certNone"));
      }

      const topoLabel = (st.siteDoc.mode === "site" && (p443.behind || p443.shared443))
        ? t("sg.port443Shared")
        : (st.siteDoc.mode === "site" ? t("sg.port443Site") : t("sg.port443Domain"));

      const dns = isObj(st.siteDoc.dns) ? st.siteDoc.dns : {};
      const ip = arr(dns.a)[0] || arr(dns.own)[0] || "—";
      const timer = (isObj(st.siteDoc.renew) && st.siteDoc.renew.by) ? st.siteDoc.renew.by : "kaskad-cert-renew.timer";
      const descText = d ? t("sg.domainDesc", { ip: ip, timer: timer }) : t("sg.domainDescEmpty");
      const descShortText = d ? t("sg.domainDescShort", { ip: ip }) : t("sg.domainDescEmpty");

      const wwwOn = Boolean(st.siteDoc.www_redirect);
      const wwwSwitch = makeEl("button", {
        type: "button",
        role: "switch",
        "aria-checked": String(wwwOn),
        "aria-label": t("sg.wwwAria"),
        class: "gx-track" + (wwwOn ? " is-on" : ""),
        disabled: st.busy || !d,
        onClick: onToggleWww
      });

      const secField = makeEl("div", { class: "sg-sec-row" },
        makeEl("span", { class: "gx-small" }, t("sg.secLabel")),
        makeEl("input", {
          type: "text",
          class: "gx-input gx-input--mono sg-sec-input",
          placeholder: t("fmt.sgSecPlaceholder"),
          value: st.secInput,
          disabled: st.busy || !d,
          onInput: (ev) => { st.secInput = ev.target.value; }
        }),
        makeEl("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-34",
          disabled: st.busy || !d,
          onClick: () => onSaveSecondary(false)
        }, t("sg.secSave")),
        st.siteDoc.secondary_domain ? makeEl("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-34",
          disabled: st.busy,
          onClick: () => onSaveSecondary(true)
        }, t("sg.secClear")) : null
      );

      const tamperBanner = checkDoc.tampered ? makeEl("div", { class: "gx-al gx-al--danger w2-guard-strip" },
        makeEl("div", { class: "gx-al__icon" }, svgIcon("warn", 15)),
        makeEl("div", { class: "gx-al__body" },
          makeEl("div", { class: "gx-al__text" }, t("sg.tamperedAlert"))
        )
      ) : null;

      return makeEl("div", { class: "gx-card w2-card-compact" },
        makeEl("div", { class: "gx-card__head" },
          makeEl("div", { class: "gx-card__lead" },
            makeEl("div", { class: "gx-card__ic" }, svgIcon("globe", 20)),
            makeEl("div", { class: "gx-card__tt" },
              makeEl("div", { class: "gx-card__titlerow" },
                makeEl("h2", { class: "gx-card__title" }, d || t("sg.noDomain")),
                certChip,
                makeEl("span", { class: "gx-chip gx-chip--tag" }, topoLabel)
              ),
              makeEl("div", { class: "gx-desc sg-desc-full" }, descText),
              makeEl("div", { class: "gx-desc sg-desc-short" }, descShortText)
            )
          ),
          makeEl("div", { class: "gx-card__acts" },
            makeEl("span", { class: "gx-inline-sw" },
              makeEl("span", null, t("sg.wwwLabel"), " ", makeEl("code", null, "www.")),
              wwwSwitch
            ),
            makeEl("button", {
              type: "button",
              class: "ga-btn ga-btn--tertiary w2-btn-34",
              disabled: st.busy || !d,
              onClick: onCheckDns
            }, t("sg.checkDns")),
            hasBackup ? makeEl("button", {
              type: "button",
              class: "ga-btn ga-btn--tertiary w2-btn-34",
              disabled: st.busy,
              onClick: onRollback
            }, t("sg.rollbackBtn")) : null
          )
        ),
        d ? secField : null,
        tamperBanner
      );
    }

    function renderScannerWorkspace() {
      const staged = isObj(st.staging) ? st.staging : null;
      const sha7 = staged ? shortSha(staged.commit_sha) : "";
      const scanOk = Boolean(staged && isObj(staged.scan) && staged.scan.ok);
      const rows = describeScanRows(staged);
      const previewUrl = buildPreviewUrl(staged);

      const stripTone = !staged ? "gx-al--plain" : (scanOk ? "gx-al--plain" : "gx-al--danger");
      const stripText = !staged
        ? t("sg.guardStripEmpty")
        : (scanOk ? t("sg.guardStripOk", { sha: sha7 }) : t("sg.guardStripBlocked", { sha: sha7 }));

      const kvRows = rows.map((r) => makeEl("div", { class: "gx-kv__row" },
        makeEl("div", { class: "gx-kv__k" }, r.title),
        makeEl("div", { class: "gx-kv__v" },
          makeEl("div", { class: "gx-kv__text" }, r.text, makeEl("small", null, r.sub))
        ),
        makeEl("div", { class: "gx-kv__end" },
          makeEl("span", { class: "gx-chip " + r.tone + " w2-badge-88", dataset: { colBadge: "04-scan" } }, r.badge)
        )
      ));

      let bottomAlert;
      if (!staged) {
        bottomAlert = makeEl("div", { class: "gx-al gx-al--plain sg-al-bottom" },
          makeEl("div", { class: "gx-al__icon" }, svgIcon("shield", 14)),
          makeEl("div", { class: "gx-al__body" },
            makeEl("div", { class: "gx-al__text" }, t("sg.idleSummary"))
          )
        );
      } else if (scanOk) {
        bottomAlert = makeEl("div", { class: "gx-al gx-al--success sg-al-bottom" },
          makeEl("div", { class: "gx-al__icon" }, svgIcon("check", 14)),
          makeEl("div", { class: "gx-al__body" },
            makeEl("div", { class: "gx-al__text" },
              makeEl("b", null, t("sg.allPassedLead")),
              t("sg.allPassedTail", { sha: sha7 })
            )
          )
        );
      } else {
        bottomAlert = makeEl("div", { class: "gx-al gx-al--danger sg-al-bottom" },
          makeEl("div", { class: "gx-al__icon" }, svgIcon("warn", 14)),
          makeEl("div", { class: "gx-al__body" },
            makeEl("div", { class: "gx-al__text" },
              makeEl("b", null, t("sg.blockedLead")),
              t("sg.blockedTail")
            )
          )
        );
      }

      const srcdocHtml = buildPreviewSrcdoc(staged, st.previewItem);
      const sandboxBody = (srcdocHtml || previewUrl)
        ? makeEl("div", { class: "sg-sandbox-iframe-wrap" },
            makeEl("iframe", Object.assign({
              class: "sg-preview-iframe",
              sandbox: "",
              referrerpolicy: "no-referrer",
              loading: "lazy",
              title: t("sg.previewHeading")
            }, srcdocHtml ? { srcdoc: srcdocHtml } : { src: previewUrl }))
          )
        : makeEl("div", { class: "w2-sandbox__canvas" },
            makeEl("div", { class: "w2-sandbox__hero" },
              makeEl("div", { class: "w2-sandbox__h" }, t("sg.sandboxEmptyTitle")),
              makeEl("div", { class: "w2-sandbox__p" }, t("sg.sandboxEmptyDesc"))
            )
          );

      return makeEl("div", { class: "sg-panel-stack" },
        makeEl("div", { class: "gx-al " + stripTone + " w2-guard-strip" },
          makeEl("div", { class: "gx-al__icon" }, svgIcon(staged && !scanOk ? "warn" : "shield", 15)),
          makeEl("div", { class: "gx-al__body" },
            makeEl("div", { class: "gx-al__text" }, stripText)
          )
        ),
        makeEl("div", { class: "w2-grid2-eq" },
          makeEl("div", { class: "sg-eq-col", dataset: { pair: "04-l" } },
            makeEl("div", { class: "sg-col-head" },
              makeEl("span", { class: "gx-label" }, t("sg.scanHeading"))
            ),
            makeEl("div", { class: "gx-kv w2-kv-scan sg-kv-tile" }, kvRows),
            bottomAlert
          ),
          makeEl("div", { class: "sg-eq-col", dataset: { pair: "04-r" } },
            makeEl("div", { class: "sg-col-head" },
              makeEl("span", { class: "gx-label sg-label-nowrap" }, t("sg.previewHeading")),
              makeEl("button", {
                type: "button",
                id: "openPreviewModalBtn",
                class: "ga-btn ga-btn--tertiary w2-btn-32",
                disabled: !staged,
                dataset: {
                  openPreview: "1",
                  repo: staged ? str(staged.repo || staged.filename || "staging") : "",
                  sha: sha7
                },
                onClick: () => {
                  if (staged) {
                    st.modalOpen = true;
                    draw();
                  }
                }
              }, svgIcon("expand", 13), makeEl("span", null, t("sg.expandPreview")))
            ),
            makeEl("div", { class: "w2-sandbox sg-sandbox-fill" },
              makeEl("div", { class: "w2-sandbox__bar" },
                makeEl("span", { class: "w2-sandbox__dots" }, makeEl("i"), makeEl("i"), makeEl("i")),
                makeEl("span", null, t("sg.sandboxBar")),
                makeEl("span", { class: staged ? "sg-bar-ok" : "sg-bar-warn" },
                  staged ? t("fmt.sgSandbox200") : t("sg.sandboxIdle"))
              ),
              sandboxBody
            ),
            makeEl("p", { class: "gx-small sg-note" }, t("sg.backupNote"))
          )
        ),
        makeEl("div", { class: "w2-card__foot" },
          makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--primary w2-btn-min168",
            disabled: st.busy || !scanOk,
            onClick: onApplyStaging
          }, svgIcon("check", 14), makeEl("span", null, t("sg.applyBtn"))),
          makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-min168",
            disabled: !staged,
            onClick: () => { st.reportOpen = true; draw(); }
          }, t("sg.reportBtn")),
          makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-min168",
            disabled: st.busy || !staged,
            onClick: onClearStaging
          }, t("sg.clearBtn")),
          st.siteDoc.mode === "site" ? makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-min168",
            disabled: st.busy,
            onClick: onCheckLiveSite
          }, t("sg.checkLiveBtn")) : null
        )
      );
    }

    function renderCatalogPanel() {
      const doc = isObj(st.catalogDoc) ? st.catalogDoc : { items: [], checked_count: 0, live_count: 0, hidden_count: 0 };
      const items = arr(doc.items).filter(isCatalogItemAlive);

      const catSelect = makeEl("select", {
        class: "gx-input",
        disabled: st.busy,
        onChange: (ev) => {
          st.catCategory = ev.target.value;
          runAction(() => loadLiveCatalog(false));
        }
      },
      makeEl("option", { value: "" }, t("sg.catAllCategories")),
      st.categories.map((c) => makeEl("option", {
        value: str(c.id),
        selected: st.catCategory === str(c.id) ? "selected" : null
      }, str(c.title || c.id))));

      const searchInput = makeEl("input", {
        type: "search",
        class: "gx-input",
        placeholder: t("sg.catSearchPlaceholder"),
        value: st.catQuery,
        disabled: st.busy,
        onInput: (ev) => { st.catQuery = ev.target.value; },
        onKeydown: (ev) => {
          if (ev.key === "Enter") {
            ev.preventDefault();
            runAction(() => loadLiveCatalog(false));
          }
        }
      });

      const listRows = items.length
        ? items.map((it, idx) => {
            const r = describeCatalogRow(it);
            return makeEl("div", { class: "gx-list__i sg-cat-row", dataset: { catId: r.id } },
              makeEl("div", { class: "gx-list__ic" + (idx === 0 && !r.commitChanged ? " gx-list__ic--accent" : "") },
                svgIcon(r.commitChanged ? "warn" : "globe", 16)),
              makeEl("div", { class: "gx-list__b" },
                makeEl("div", { class: "gx-list__t" }, makeEl("span", { class: "gx-list__title" }, r.title)),
                makeEl("div", { class: "gx-list__meta" }, r.metaText)
              ),
              makeEl("span", { class: "w2-mono-pill " + r.shaTone + " w2-cat-sha", dataset: { catCol: "sha" } }, r.shaLabel),
              makeEl("span", { class: "gx-chip " + r.statusTone + " w2-cat-st", dataset: { catCol: "st" } }, r.statusText),
              makeEl("div", { class: "sg-cat-acts", dataset: { catCol: "btn" } },
                makeEl("button", {
                  type: "button",
                  class: "ga-btn ga-btn--tertiary",
                  disabled: st.busy,
                  dataset: { catPreview: r.id },
                  onClick: () => onPreviewCatalogItem(it)
                }, svgIcon("expand", 13), makeEl("span", null, t("sg.catPreviewBtn"))),
                makeEl("button", {
                  type: "button",
                  class: "ga-btn " + (idx === 0 && !r.commitChanged ? "ga-btn--primary" : "ga-btn--tertiary"),
                  disabled: st.busy,
                  dataset: { catInstall: r.id },
                  onClick: () => onInstallCatalogItem(it)
                }, r.actionText)
              )
            );
          })
        : [makeEl("div", { class: "gx-small" }, t("sg.catEmpty"))];

      return makeEl("div", { id: "tabPanelCatalog", class: "sg-panel-stack", hidden: st.tab !== "catalog" },
        makeEl("div", { class: "sg-cat-toolbar" },
          catSelect,
          searchInput,
          makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-36",
            disabled: st.busy,
            onClick: () => runAction(() => loadLiveCatalog(true))
          }, t("sg.catRefreshBtn"))
        ),
        makeEl("div", { class: "gx-list w2-cat-list" }, listRows)
      );
    }

    function renderZipPanel() {
      const fileInput = makeEl("input", {
        type: "file",
        id: "siteZipInput",
        accept: ".zip,application/zip",
        hidden: true,
        onChange: (ev) => {
          const f = ev.target.files && ev.target.files[0];
          if (f) onZipSelected(f);
        }
      });
      const hasZipStaged = isObj(st.staging) && st.staging.source_kind === "zip";
      return makeEl("div", { id: "tabPanelZip", class: "sg-panel-stack", hidden: st.tab !== "zip" },
        makeEl("div", { class: "gx-al gx-al--plain" },
          makeEl("div", { class: "gx-al__icon" }, svgIcon("zip", 15)),
          makeEl("div", { class: "gx-al__body" },
            makeEl("div", { class: "gx-al__text" }, t("sg.zipBanner"))
          )
        ),
        fileInput,
        makeEl("div", { class: "w2-card__foot" },
          makeEl("button", {
            type: "button",
            id: "pickZipBtn",
            class: "ga-btn ga-btn--primary w2-btn-36",
            disabled: st.busy,
            onClick: () => fileInput.click()
          }, t("sg.zipPickBtn"))
        ),
        hasZipStaged ? renderScannerWorkspace() : null
      );
    }

    function renderPreviewModal() {
      const staged = isObj(st.staging) ? st.staging : null;
      const sha7 = staged ? shortSha(staged.commit_sha) : "—";
      const repoLabel = staged
        ? str((isObj(st.previewItem) && st.previewItem.name) || staged.repo || staged.filename || "staging")
        : "staging";
      const scanOk = Boolean(staged && isObj(staged.scan) && staged.scan.ok);
      const previewUrl = buildPreviewUrl(staged);
      const srcdocHtml = buildPreviewSrcdoc(staged, st.previewItem);
      const domain = str(st.siteDoc.domain || "localhost");

      const closeFn = () => {
        st.modalOpen = false;
        draw();
      };

      if (!st.modalOpen || !staged) return null;
      const backdrop = makeEl("div", {
        class: "w2-modal-backdrop",
        id: "sitePreviewModal",
        role: "presentation",
        hidden: false,
        onClick: (ev) => { if (ev.target === backdrop) closeFn(); }
      },
      makeEl("div", {
        class: "gx-dlg w2-dlg-preview",
        role: "dialog",
        "aria-modal": "true",
        "aria-labelledby": "previewModalTitle"
      },
        makeEl("div", { class: "gx-sheet__head" },
          makeEl("div", { class: "gx-sheet__ic" }, svgIcon("globe", 20)),
          makeEl("div", { class: "gx-sheet__tt" },
            makeEl("h2", { class: "gx-sheet__title", id: "previewModalTitle" }, t("sg.modalTitle", { repo: repoLabel, sha: sha7 })),
            makeEl("div", { class: "gx-sheet__sub" }, t("sg.modalSub"))
          ),
          K && K.apeButton ? K.apeButton("themes") : null,
          makeEl("div", {
            class: "gx-seg",
            id: "previewVpSeg",
            role: "radiogroup",
            "aria-label": t("sg.vpAria")
          },
            makeEl("button", {
              type: "button",
              dataset: { vp: "desktop" },
              "aria-pressed": String(st.modalVp === "desktop"),
              onClick: () => { st.modalVp = "desktop"; draw(); }
            }, svgIcon("desktop", 14), makeEl("span", null, t("sg.vpDesktop"))),
            makeEl("button", {
              type: "button",
              dataset: { vp: "mobile" },
              "aria-pressed": String(st.modalVp === "mobile"),
              onClick: () => { st.modalVp = "mobile"; draw(); }
            }, svgIcon("mobile", 14), makeEl("span", null, t("sg.vpMobile")))
          ),
          makeEl("button", {
            type: "button",
            class: "gx-close",
            id: "closePreviewModalBtn",
            "aria-label": t("sg.closeAria"),
            dataset: { closePreview: "1" },
            onClick: closeFn
          }, svgIcon("close", 16))
        ),
        makeEl("div", { class: "gx-dlg__body" },
          makeEl("div", { class: "w2-preview-stage" },
            makeEl("div", {
              class: "w2-sandbox w2-preview-frame" + (st.modalVp === "mobile" ? " is-mobile" : ""),
              id: "previewFrame"
            },
              makeEl("div", { class: "w2-sandbox__bar" },
                makeEl("span", { class: "w2-sandbox__dots" }, makeEl("i"), makeEl("i"), makeEl("i")),
                makeEl("span", null, t("fmt.sgSandboxModalBar", { domain: domain })),
                makeEl("span", { class: "sg-bar-ok" }, t("sg.sandboxModal200"))
              ),
              (srcdocHtml || previewUrl) ? makeEl("iframe", Object.assign({
                class: "sg-preview-iframe",
                sandbox: "",
                referrerpolicy: "no-referrer",
                title: t("sg.previewHeading")
              }, srcdocHtml ? { srcdoc: srcdocHtml } : { src: previewUrl })) : null
            )
          )
        ),
        makeEl("div", { class: "gx-dlg__foot" },
          makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-36",
            dataset: { closePreview: "1" },
            onClick: closeFn
          }, t("sg.closeBtn")),
          makeEl("div", { class: "sg-modal-foot-end" },
            makeEl("span", { class: "w2-mono-pill " + (scanOk ? "w2-mono-pill--ok" : "w2-mono-pill--warn") },
              t("fmt.sgCommitPill", { sha: sha7 })),
            makeEl("button", {
              type: "button",
              class: "ga-btn ga-btn--primary w2-btn-36",
              id: "previewModalApply",
              disabled: st.busy || !scanOk,
              onClick: onApplyStaging
            }, svgIcon("check", 14), makeEl("span", null, t("sg.modalInstallBtn")))
          )
        )
      ));
      return backdrop;
    }

    function renderReportModal() {
      const staged = isObj(st.staging) ? st.staging : null;
      const sha7 = staged ? shortSha(staged.commit_sha) : "—";
      const findings = staged && isObj(staged.scan) ? arr(staged.scan.findings) : [];
      const closeFn = () => { st.reportOpen = false; draw(); };

      if (!st.reportOpen || !staged) return null;
      const backdrop = makeEl("div", {
        class: "w2-modal-backdrop",
        id: "siteScanReportModal",
        role: "presentation",
        hidden: false,
        onClick: (ev) => { if (ev.target === backdrop) closeFn(); }
      },
      makeEl("div", {
        class: "gx-dlg sg-dlg-report",
        role: "dialog",
        "aria-modal": "true",
        "aria-labelledby": "scanReportTitle"
      },
        makeEl("div", { class: "gx-sheet__head" },
          makeEl("div", { class: "gx-sheet__ic" }, svgIcon("shield", 20)),
          makeEl("div", { class: "gx-sheet__tt" },
            makeEl("h2", { class: "gx-sheet__title", id: "scanReportTitle" }, t("sg.reportModalTitle", { sha: sha7 }))
          ),
          K && K.apeButton ? K.apeButton("themes") : null,
          makeEl("button", {
            type: "button",
            class: "gx-close",
            "aria-label": t("sg.closeAria"),
            onClick: closeFn
          }, svgIcon("close", 16))
        ),
        makeEl("div", { class: "gx-dlg__body" },
          findings.length
            ? makeEl("div", { class: "sg-report-list" },
                findings.map((f) => makeEl("div", null,
                  "[" + str(f.layer) + "] " + str(f.file) + ":" + str(f.line || 1) + " · " + str(f.rule) +
                  (f.snippet ? " — " + str(f.snippet) : "")
                ))
              )
            : makeEl("div", { class: "gx-al gx-al--success" },
                makeEl("div", { class: "gx-al__icon" }, svgIcon("check", 15)),
                makeEl("div", { class: "gx-al__body" },
                  makeEl("div", { class: "gx-al__text" }, t("sg.reportNoFindings"))
                )
              )
        ),
        makeEl("div", { class: "gx-dlg__foot" },
          makeEl("button", {
            type: "button",
            class: "ga-btn ga-btn--primary w2-btn-36",
            onClick: closeFn
          }, t("sg.closeBtn"))
        )
      ));
      return backdrop;
    }

    function openPreviewModal() {
      if (isObj(st.staging)) {
        st.modalOpen = true;
        draw();
      }
    }

    function draw() {
      if (!mountEl) return;
      const siteSub = isObj(st.siteDoc.site) ? st.siteDoc.site : {};
      const guard = isObj(siteSub.guard) ? siteSub.guard : {};
      const activeSha = shortSha((isObj(st.staging) && st.staging.commit_sha) || guard.commit_sha);
      const stagedBranch = isObj(st.staging) && st.staging.branch ? st.staging.branch : "main";
      const idx = tabIndex(st.tab);

      const urlInput = makeEl("input", {
        type: "text",
        class: "gx-input gx-input--mono sg-input-40" + (isObj(st.staging) && st.staging.source_kind !== "zip" ? " is-good" : ""),
        placeholder: t("fmt.sgGhUrlPlaceholder"),
        value: st.ghUrl,
        disabled: st.busy,
        onInput: (ev) => { st.ghUrl = ev.target.value; },
        onKeydown: (ev) => {
          if (ev.key === "Enter") {
            ev.preventDefault();
            onStageGithub(st.ghUrl, null, null, false);
          }
        }
      });

      const mainCard = makeEl("div", { class: "gx-card w2-card-compact" },
        makeEl("div", { class: "gx-card__head" },
          makeEl("div", { class: "gx-card__lead" },
            makeEl("div", { class: "gx-card__ic" }, svgIcon("shield", 20)),
            makeEl("div", { class: "gx-card__tt" },
              makeEl("div", { class: "gx-card__titlerow" },
                makeEl("h2", { class: "gx-card__title" }, t("sg.cardTitle")),
                makeEl("span", { class: "w2-mono-pill w2-mono-pill--accent" },
                  activeSha ? t("fmt.sgCommitPill", { sha: activeSha }) : t("fmt.sgCommitNone"))
              ),
              makeEl("div", { class: "gx-desc sg-desc-full" }, t("sg.cardDesc")),
              makeEl("div", { class: "gx-desc sg-desc-short" }, t("sg.cardDescShort"))
            )
          ),
          makeEl("div", { class: "gx-card__acts" },
            makeEl("span", { class: "gx-chip " + (activeSha ? "gx-chip--success" : "gx-chip--tag") },
              activeSha ? t("fmt.sgTplHealthAlive") : t("fmt.sgTplHealthIdle"))
          )
        ),
        makeEl("div", { class: "w2-src-row" },
          makeEl("div", { class: "gx-field" },
            makeEl("label", { class: "gx-field__l" }, t("sg.srcLabel")),
            makeEl("div", {
              class: "gx-slide sg-source-slide",
              id: "siteSourceTabs",
              role: "tablist",
              "aria-label": t("sg.srcAria"),
              dataset: { idx: String(idx) }
            },
              makeEl("div", { class: "gx-slide__thumb", "aria-hidden": "true" }),
              TAB_ORDER.map((key, i) => makeEl("button", {
                type: "button",
                role: "tab",
                dataset: { tab: key },
                "aria-selected": String(i === idx),
                onClick: () => onSwitchTab(key)
              }, key === "catalog" ? t("sg.tabCatalog") : (key === "github" ? t("fmt.sgTabGithub") : t("sg.tabZip"))))
            )
          ),
          makeEl("div", { class: "gx-field" },
            makeEl("label", { class: "gx-field__l" },
              t("sg.ghUrlLabel"),
              (isObj(st.staging) && st.staging.source_kind !== "zip" && activeSha)
                ? makeEl("span", { class: "gx-opt" }, t("sg.ghPinnedOpt", { sha: activeSha, branch: stagedBranch }))
                : null
            ),
            makeEl("div", { class: "gx-field__row" },
              urlInput,
              makeEl("button", {
                type: "button",
                class: "ga-btn ga-btn--tertiary sg-btn-40",
                disabled: st.busy,
                onClick: () => onStageGithub(st.ghUrl, null, null, false)
              }, isObj(st.staging) && st.staging.source_kind !== "zip" ? t("sg.ghCheckAgain") : t("sg.ghStageBtn"))
            )
          )
        ),
        makeEl("div", { id: "tabPanelGithub", class: "sg-panel-stack", hidden: st.tab !== "github" },
          renderScannerWorkspace()
        ),
        renderCatalogPanel(),
        renderZipPanel()
      );

      while (mountEl.firstChild) mountEl.removeChild(mountEl.firstChild);
      const wrap = makeEl("div", { class: "sg-part w2-sg-root" },
        renderDomainCard(),
        mainCard,
        renderPreviewModal(),
        renderReportModal()
      );
      mountEl.appendChild(wrap);
    }

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape" && (st.modalOpen || st.reportOpen)) {
          st.modalOpen = false;
          st.reportOpen = false;
          draw();
        }
      });
    }

    draw();
    return { state: st, refreshStatus, loadLiveCatalog, openPreviewModal, draw };
  }

  let activeCtrl = null;

  const api = {
    build(box, siteDoc) {
      activeCtrl = createController(box, siteDoc);
      if (!siteDoc) {
        activeCtrl.refreshStatus().catch(() => {});
      }
      return activeCtrl;
    },
    mount(elTarget, siteDoc) {
      activeCtrl = createController(elTarget, siteDoc);
      return activeCtrl;
    },
    render(box, siteDoc) {
      return api.build(box, siteDoc);
    },
    refresh() {
      return activeCtrl ? activeCtrl.refreshStatus() : Promise.resolve();
    },
    openPreviewModal() {
      if (activeCtrl) activeCtrl.openPreviewModal();
    },
    pure: {
      TAB_ORDER,
      tabIndex,
      shortSha,
      repoSlugOf,
      formatDateRu,
      apiBaseUrl,
      buildPreviewUrl,
      isCatalogItemAlive,
      buildPreviewSrcdoc,
      describeCatalogRow,
      describeScanRows
    }
  };

  if (typeof window !== "undefined") {
    window.KaskadSiteGuard = api;
  }
  if (K && typeof K.part === "function") {
    K.part("site-guard", api);
  }
})();
