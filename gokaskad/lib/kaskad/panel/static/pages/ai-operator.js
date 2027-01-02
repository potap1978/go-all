/* Kaskad Wave 2 (2E) — Settings -> Bot & AI Agent (Concept B1: 3 Equal-Width Stacked gx-card Cards + 3-Step Wizard).
   Registers as window.KaskadAiOperator AND hooks into KaskadPanel (part / page) when available.
   Strict CSP: zero inline styles, zero DOM .style mutations (SVG meter), zero hardcoded network URLs. */
"use strict";

(() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const PROVIDERS = [
    { id: "openai", label: "OpenAI", descKey: "aio.wiz.provDescOpenai" },
    { id: "gemini", label: "Gemini", descKey: "aio.wiz.provDescGemini" },
    { id: "groq", label: "Groq", descKey: "aio.wiz.provDescGroq" },
    { id: "openrouter", label: "OpenRouter", descKey: "aio.wiz.provDescOpenrouter" },
    { id: "ollama", label: "Ollama", descKey: "aio.wiz.provDescOllama" },
  ];
  const OAUTH_PROVIDERS = ["openrouter", "openai", "gemini"];
  const MODES = ["helper", "operator", "autopilot"];
  const VOICE_SCOPES = ["readonly", "all_confirm", "safe"];

  const MODE_LABEL_KEY = {
    helper: "aio.c3.mode.helper",
    operator: "aio.c3.mode.operator",
    autopilot: "aio.c3.mode.autopilot",
  };
  const MODE_DESC_KEY = {
    helper: "aio.c3.desc.helper",
    operator: "aio.c3.desc.operator",
    autopilot: "aio.c3.desc.autopilot",
  };
  const VS_LABEL_KEY = {
    readonly: "aio.c4.vs.readonly",
    all_confirm: "aio.c4.vs.all_confirm",
    safe: "aio.c4.vs.safe",
  };
  const VS_DESC_KEY = {
    readonly: "aio.c4.vsDesc.readonly",
    all_confirm: "aio.c4.vsDesc.all_confirm",
    safe: "aio.c4.vsDesc.safe",
  };

  const S = {
    host: null,
    doc: null,
    selectedProvider: "openai",
    selectedModel: "",
    keyDraft: "",
    urlDraft: "",
    newTokenScope: "mcp:read",
    clientName: "",
    issuedTokenOnce: "",
    issuedTokenId: "",
    mcpStepActive: 1,
    liveModels: {},
    liveModelMeta: {},
    modelsQueried: {},
    modelsFetching: false,
    modelAuthError: null,
    wizardOpen: false,
    wizardStep: 1,
    oauthOpen: false,
    oauthFlow: null,
    oauthPasteDraft: "",
    oauthClientIdDraft: "",
    oauthClientSecDraft: "",
    memSearchDraft: "",
    notice1: "",
    notice1Err: false,
    notice2: "",
    notice2Err: false,
    notice3: "",
    busy: false,
  };

  function detectLang() {
    const K = window.KaskadPanel;
    if (K && K.lang) return String(K.lang).toLowerCase().indexOf("en") === 0 ? "en" : "ru";
    const htmlLang = (document.documentElement.getAttribute("lang") || "").toLowerCase();
    return htmlLang.indexOf("en") === 0 ? "en" : "ru";
  }

  function dict() {
    const ru = (window.KASKAD_I18N_ADD && window.KASKAD_I18N_ADD["ai-operator"]) || {};
    if (detectLang() === "en") {
      const en = (window.KASKAD_I18N_ADD_EN && window.KASKAD_I18N_ADD_EN["ai-operator"]) || {};
      return Object.assign({}, ru, en);
    }
    return ru;
  }

  function tr(key, vars) {
    const d = dict();
    const K = window.KaskadPanel;
    let raw = "";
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

  function defaultUrlFor(prov) {
    const urls = (S.doc && S.doc.default_base_urls) || {};
    return urls[prov] || "";
  }

  function providerLabel(provId) {
    const found = PROVIDERS.find((p) => p.id === provId);
    return found ? found.label : String(provId || "AI");
  }

  function mk(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach((k) => {
        const v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") node.className = String(v);
        else if (k === "text") node.textContent = String(v);
        else if (k === "value") node.value = String(v);
        else if (k === "checked") node.checked = Boolean(v);
        else if (k === "disabled") node.disabled = Boolean(v);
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

  function buildSvgMeter(pctValue, isWarn) {
    const pct = Math.min(100, Math.max(0, Number(pctValue || 0)));
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "w2-meter-svg");
    svg.setAttribute("viewBox", "0 0 100 6");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");

    const bg = document.createElementNS(SVG_NS, "rect");
    bg.setAttribute("class", "w2-meter-bg");
    bg.setAttribute("x", "0");
    bg.setAttribute("y", "0");
    bg.setAttribute("width", "100");
    bg.setAttribute("height", "6");
    bg.setAttribute("rx", "3");
    svg.appendChild(bg);

    const fg = document.createElementNS(SVG_NS, "rect");
    fg.setAttribute("class", "w2-meter-fg" + (isWarn ? " w2-meter-fg--warn" : ""));
    fg.setAttribute("x", "0");
    fg.setAttribute("y", "0");
    fg.setAttribute("width", String(pct));
    fg.setAttribute("height", "6");
    fg.setAttribute("rx", "3");
    svg.appendChild(fg);

    return mk("div", { class: "w2-meter" }, [svg]);
  }

  async function apiJson(method, path, bodyObj) {
    const K = window.KaskadPanel;
    const normPath = "/" + String(path || "").replace(/^\//, "");
    if (K && typeof K.req === "function") {
      try {
        const res = await K.req(method, normPath, bodyObj);
        return res || { ok: true };
      } catch (err) {
        // keep the HTTP status and the 202 «pending» marker of a device-code poll (K.req throws on ok:false)
        return {
          ok: false,
          error: (err && err.message) || "Request failed",
          status: (err && err.status) || 0,
          code: (err && err.code) || "",
          pending: Boolean(err && err.body && err.body.pending),
        };
      }
    }

    const headers = { Accept: "application/json" };
    if (method !== "GET") headers["X-Kaskad-Admin"] = "1";
    const opts = { method, headers, credentials: "same-origin" };
    if (bodyObj !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(bodyObj);
    }
    let resp;
    try {
      resp = await fetch(resolveApiUrl(normPath), opts);
    } catch (_err) {
      return { ok: false, error: "Network error", status: 0 };
    }
    let data = null;
    try {
      data = await resp.json();
    } catch (_e) {
      data = { ok: false, error: "HTTP " + resp.status, status: resp.status };
    }
    if (data && typeof data === "object") {
      if (data.status === undefined) data.status = resp.status;
      return data;
    }
    return { ok: false, error: "Network error", status: resp.status || 0 };
  }

  const CLIENT_PRICING_RULES = [
    ["gpt-6.3-astra", 5, null, null],
    ["gpt-6.2-astra", 4, 2.5, 15.0],
    ["gpt-6.2-sol", 4, 1.5, 10.0],
    ["gpt-6.1-terra", 3, 1.5, 10.0],
    ["gpt-6.1-sol", 3, 1.5, 10.0],
    ["gpt-6-astra", 4, 2.5, 15.0],
    ["gpt-6-sol", 3, 1.25, 10.0],
    ["gpt-6-luna", 2, 0.3, 1.5],
    ["gpt-6", 3, 1.5, 10.0],
    ["gpt-5.6-sol", 3, 1.25, 10.0],
    ["gpt-5.6-terra", 3, 1.25, 10.0],
    ["gpt-5.6-luna", 2, 0.25, 1.25],
    ["gpt-5.4", 4, 2.5, 10.0],
    ["gpt-5-pro", 5, 15.0, 60.0],
    ["gpt-5-codex-mini", 2, 0.4, 1.6],
    ["gpt-5-mini", 2, 0.25, 2.0],
    ["gpt-5-nano", 1, 0.05, 0.4],
    ["gpt-5-codex", 4, 1.25, 10.0],
    ["gpt-5", 3, 1.25, 10.0],
    ["o3-pro", 5, 20.0, 80.0],
    ["o3-mini", 3, 1.1, 4.4],
    ["o3", 5, 2.0, 8.0],
    ["o4-mini", 3, 1.1, 4.4],
    ["o1-mini", 2, 1.1, 4.4],
    ["o1", 4, 15.0, 60.0],
    ["gpt-4.1-nano", 1, 0.1, 0.4],
    ["gpt-4.1-mini", 2, 0.4, 1.6],
    ["gpt-4.1", 3, 2.0, 8.0],
    ["gpt-4o-mini", 2, 0.15, 0.6],
    ["chatgpt-4o", 3, 2.5, 10.0],
    ["gpt-4o", 3, 2.5, 10.0],
    ["gpt-4-turbo", 3, 10.0, 30.0],
    ["gpt-3.5-turbo", 1, 0.5, 1.5],
    ["gemini-3", 5, 1.25, 10.0],
    ["gemini-2.5-pro", 5, 1.25, 10.0],
    ["gemini-2.5-flash-lite", 2, 0.1, 0.4],
    ["gemini-2.5-flash", 3, 0.3, 2.5],
    ["gemini-2.0-flash-lite", 2, 0.075, 0.3],
    ["gemini-2.0-flash", 3, 0.1, 0.4],
    ["gemini-1.5-pro", 4, 1.25, 5.0],
    ["gemini-1.5-flash", 3, 0.075, 0.3],
    ["claude-opus-4", 5, 15.0, 75.0],
    ["claude-3.7-sonnet", 4, 3.0, 15.0],
    ["claude-sonnet-4", 4, 3.0, 15.0],
    ["claude-3.5-sonnet", 3, 3.0, 15.0],
    ["claude-3-5-sonnet", 3, 3.0, 15.0],
    ["claude-3.5-haiku", 2, 0.8, 4.0],
    ["claude-3-5-haiku", 2, 0.8, 4.0],
    ["claude-haiku", 2, 0.8, 4.0],
    ["deepseek-r1", 5, 0.55, 2.19],
    ["deepseek-reasoner", 5, 0.55, 2.19],
    ["deepseek-chat", 4, 0.27, 1.1],
    ["deepseek-v3", 4, 0.27, 1.1],
    ["qwq-32b", 4, 0.29, 0.39],
    ["qwen-qwq-32b", 4, 0.29, 0.39],
    ["qwen3-235b", 5, 0.6, 2.4],
    ["qwen3-32b", 4, 0.29, 0.59],
    ["qwen-2.5-72b", 4, 0.35, 0.4],
    ["llama-3.3-70b", 4, 0.59, 0.79],
    ["llama-3.1-70b", 4, 0.59, 0.79],
    ["llama-4-maverick", 4, 0.2, 0.6],
    ["llama-4-scout", 3, 0.11, 0.34],
    ["llama-3.1-8b", 3, 0.05, 0.08],
    ["mixtral-8x7b", 3, 0.24, 0.24],
    ["gemma2-9b", 3, 0.2, 0.2],
  ];

  function fmtUsdNum(val) {
    const n = Number(val);
    if (!isFinite(n)) return "";
    if (n === 0) return "0";
    if (n >= 1 && Math.abs(n - Math.round(n)) < 0.001) return n.toFixed(2).replace(/\.00$/, "");
    if (n >= 0.1) return n.toFixed(2).replace(/0$/, "").replace(/\.$/, "");
    return n.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
  }

  function starsText(n) {
    if (!Number(n)) return tr("aio.rating.unknown");
    const s = Math.max(1, Math.min(5, Math.round(Number(n))));
    return "★★★★★".slice(0, s) + "☆☆☆☆☆".slice(0, 5 - s);
  }

  function getModelMeta(prov, modelId, isOAuth) {
    const mid = String(modelId || "").trim();
    const liveBag = (S.liveModelMeta && S.liveModelMeta[prov]) || {};
    const docBag = (S.doc && S.doc.model_meta && S.doc.model_meta[prov]) || {};
    if (liveBag[mid]) return liveBag[mid];
    if (docBag[mid]) return docBag[mid];
    const low = mid.toLowerCase();
    const short = low.indexOf("/") >= 0 ? low.split("/").pop() : low;
    if (prov === "ollama") {
      let st = 3;
      if (/70b|72b|671b|235b|123b/.test(short)) st = 5;
      else if (/32b|34b|27b|22b|16b|14b/.test(short)) st = 4;
      else if (/1b|1\.5b|2b|3b/.test(short)) st = 2;
      return { stars: st, in_usd: 0, out_usd: 0, local: true, sub_included: false };
    }
    const base = short.split(":")[0].replace(/-(?:\d{4}-\d{2}-\d{2}|\d{8}|latest)$/, "");
    for (let i = 0; i < CLIENT_PRICING_RULES.length; i++) {
      const r = CLIENT_PRICING_RULES[i];
      if (base === r[0]) {
        return { stars: r[1], in_usd: r[2], out_usd: r[3], local: false, sub_included: Boolean(prov === "openai" && isOAuth) };
      }
    }
    return { stars: null, in_usd: null, out_usd: null, local: false, sub_included: Boolean(prov === "openai" && isOAuth) };
  }

  function formatCostBadge(meta) {
    if (!meta) return tr("aio.c1.priceUnknown");
    if (meta.local) return tr("aio.c1.priceFreeLocal");
    if (meta.sub_included) return tr("aio.c1.priceSubFree");
    const outUsd = Number(meta.out_usd);
    if (isFinite(outUsd) && meta.out_usd !== null && meta.out_usd !== undefined) {
      if (outUsd >= 12) return tr("aio.c1.priceTier3");
      if (outUsd >= 2) return tr("aio.c1.priceTier2");
      return tr("aio.c1.priceTier1");
    }
    return tr("aio.c1.priceUnknown");
  }

  function formatModelPrice(meta) {
    if (!meta) return tr("aio.c1.priceUnknown");
    if (meta.local) return tr("aio.c1.priceFreeLocal");
    const hasUsd = meta.in_usd !== null && meta.in_usd !== undefined && meta.out_usd !== null && meta.out_usd !== undefined;
    if (meta.sub_included) return tr("aio.c1.priceSubFree");
    if (hasUsd) {
      return tr("aio.c1.priceUsd", { inUsd: fmtUsdNum(meta.in_usd), outUsd: fmtUsdNum(meta.out_usd) });
    }
    return tr("aio.c1.priceUnknown");
  }

  function formatModelOptionLabel(prov, modelId, isOAuth) {
    const meta = getModelMeta(prov, modelId, isOAuth);
    return modelId + "  ·  " + starsText(meta.stars) + "  ·  " + formatModelPrice(meta);
  }

  function cleanExitLabel(rawVal) {
    if (rawVal === null || rawVal === undefined) return "";
    if (typeof rawVal === "object") {
      const obj = rawVal;
      const candCc = obj.actual || obj.ACTUAL || obj.code || obj.CODE || obj.cc || obj.CC || obj.expected || obj.EXPECTED || "";
      const cc = /^[A-Za-z]{2}$/.test(String(candCc).trim()) ? String(candCc).trim().toUpperCase() : "";
      const nm = typeof obj.name === "string" ? obj.name.trim() : "";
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

  function sanitizeOAuthUrl(rawUrl) {
    try {
      const u = new URL(String(rawUrl || ""));
      if (u.protocol !== "https:" && u.protocol !== "http:") return "";
      const cid = u.searchParams.get("client_id") || "";
      if (cid === "kt2_custom_pkce_client") return "";
      if (u.hostname.toLowerCase().indexOf("openai") >= 0 && cid && cid.indexOf("app_") !== 0) {
        return "";
      }
      return u.href;
    } catch (_e) {
      return "";
    }
  }

  function providerIsAuthenticated(prov, doc) {
    const d = doc || S.doc || {};
    if (prov === "ollama") {
      return Boolean(S.modelsQueried.ollama || (d.configured && d.config && d.config.provider === "ollama"));
    }
    const oa = (d.oauth && d.oauth[prov]) || {};
    const oauthOn = Boolean(OAUTH_PROVIDERS.indexOf(prov) >= 0 && oa.connected && (oa.auth_mode === "oauth" || oa.method === "pkce"));
    const hasSavedKey = Boolean((d.has_key && d.has_key[prov]) || (d.masked_keys && d.masked_keys[prov]));
    const hasQueriedDraft = Boolean(S.modelsQueried[prov] && S.keyDraft && S.keyDraft.trim());
    return Boolean(oauthOn || hasSavedKey || hasQueriedDraft);
  }

  let modelRequest = 0;
  async function fetchProviderModels(prov, silent) {
    const request = ++modelRequest;
    const draft = S.wizardOpen;
    const targetProv = prov || S.selectedProvider;
    const oaInfo = (S.doc && S.doc.oauth && S.doc.oauth[targetProv]) || {};
    const oaOn = Boolean(OAUTH_PROVIDERS.indexOf(targetProv) >= 0 && oaInfo.connected && (oaInfo.auth_mode === "oauth" || oaInfo.method === "pkce"));
    S.modelsFetching = true;
    if (!silent) draw();
    const res = await apiJson("POST", "/api/gw/ai/models", {
      provider: targetProv,
      api_key: S.selectedProvider === targetProv && !oaOn ? S.keyDraft : undefined,
      base_url: !oaOn && S.selectedProvider === targetProv ? S.urlDraft : undefined,
    });
    if (request !== modelRequest || (draft && !S.wizardOpen)) return false;
    S.modelsFetching = false;
    if (res && res.ok && Array.isArray(res.models)) {
      if (S.modelAuthError && S.modelAuthError.provider === targetProv) S.modelAuthError = null;
      S.liveModels[targetProv] = res.models;
      if (res.model_meta && typeof res.model_meta === "object") {
        S.liveModelMeta[targetProv] = Object.assign({}, S.liveModelMeta[targetProv] || {}, res.model_meta);
      }
      S.modelsQueried[targetProv] = true;
      if (S.selectedProvider === targetProv) {
        if (res.models.length && res.models.indexOf(S.selectedModel) < 0) {
          S.selectedModel = res.models[0];
        } else if (!res.models.length && targetProv === "ollama") {
          S.selectedModel = "";
        }
        if (!silent) {
          S.notice1Err = false;
          S.notice1 = tr("aio.wiz.modelsLoaded", { count: res.models.length });
        }
      }
      draw();
      return true;
    }
    // An automatic lookup runs even with the operator card collapsed.
    const authFailed = res && res.code === "ai_auth_required";
    if (authFailed && !draft && S.selectedProvider === targetProv) {
      S.modelAuthError = { provider: targetProv, message: res.error };
      draw();
    } else if ((!silent || authFailed) && S.selectedProvider === targetProv) {
      S.notice1Err = true;
      S.notice1 = (res && res.error) || "Error";
      draw();
    }
    return false;
  }

  function syncDraftFromDoc(doc) {
    if (!doc || !doc.config) return;
    const cfg = doc.config;
    S.selectedProvider = cfg.provider || "openai";
    S.selectedModel = cfg.model || "";
    S.keyDraft = (doc.masked_keys && doc.masked_keys[S.selectedProvider]) || "";
    S.urlDraft = cfg.base_url || (S.selectedProvider === "ollama" ? cfg.effective_base_url || defaultUrlFor("ollama") : "");
    const oa = (doc.oauth && doc.oauth[S.selectedProvider]) || {};
    S.oauthClientIdDraft = S.selectedProvider === "gemini" ? (oa.client_id || "") : "";
  }

  async function loadStatus(memQuery, fetchModels = true) {
    const owner = S.host;
    let url = "/api/gw/ai/status?lang=" + encodeURIComponent(detectLang());
    if (memQuery) {
      url += "&mem_q=" + encodeURIComponent(String(memQuery));
    }
    const res = await apiJson("GET", url);
    if (owner !== S.host) return res;
    if (res && res.ok) {
      S.doc = res;
      if (!S.wizardOpen && !memQuery) {
        syncDraftFromDoc(res);
      }
      draw();
      if (fetchModels && providerIsAuthenticated(S.selectedProvider, res) && !S.liveModels[S.selectedProvider]) {
        fetchProviderModels(S.selectedProvider, true);
      }
    }
    return res;
  }

  function modelsForProvider(prov) {
    if (Array.isArray(S.liveModels[prov])) return S.liveModels[prov];
    const cur = S.doc && S.doc.curated_models && S.doc.curated_models[prov];
    const base = Array.isArray(cur) ? cur.slice() : [];
    const cfg = (S.doc && S.doc.config) || {};
    if (cfg.provider === prov && cfg.model && base.indexOf(cfg.model) < 0) {
      base.unshift(cfg.model);
    }
    return base;
  }

  function kvRow(kText, vText, mono) {
    return mk("div", { class: "w2-kv-row" }, [
      mk("span", { class: "w2-kv-row__k", text: kText }),
      mk("span", { class: "w2-kv-row__v" + (mono ? " w2-kv-row__v--mono" : ""), text: vText }),
    ]);
  }

  function selectProviderDraft(provId) {
    if (provId !== "openai") return;
    const doc = S.doc || {};
    S.selectedProvider = provId;
    S.keyDraft = (doc.masked_keys && doc.masked_keys[provId]) || "";
    const mlist = modelsForProvider(provId);
    const savedSameProv = doc.config && doc.config.provider === provId ? doc.config.model : "";
    S.selectedModel = savedSameProv || mlist[0] || "";
    S.urlDraft = provId === "ollama" || provId === "openrouter" ? defaultUrlFor(provId) : "";
    const oaNext = (doc.oauth && doc.oauth[provId]) || {};
    S.oauthClientIdDraft = provId === "gemini" ? (oaNext.client_id || "") : "";
    S.oauthClientSecDraft = "";
    stopOAuthPoll();
    S.oauthOpen = false;
    S.oauthFlow = null;
    S.oauthPasteDraft = "";
    S.notice1 = "";
    draw();
    if (providerIsAuthenticated(provId, doc) && !S.liveModels[provId]) {
      fetchProviderModels(provId, true);
    }
  }

  function openWizard(initialStep) {
    if (S.doc) syncDraftFromDoc(S.doc);
    if (S.selectedProvider !== "openai") selectProviderDraft("openai");
    S.wizardStep = initialStep || 1;
    S.wizardOpen = true;
    S.notice1 = "";
    draw();
  }

  function closeWizard() {
    stopOAuthPoll();
    S.wizardOpen = false;
    S.oauthOpen = false;
    S.oauthFlow = null;
    S.oauthPasteDraft = "";
    draw();
  }

  /* ── OpenAI sign-in without manual copying: device-code auto-poll + clipboard/paste auto-submit (PKCE fallback) ── */
  let oauthPollTimer = null;
  let oauthStartGen = 0;

  function stopOAuthPoll() {
    oauthStartGen += 1;
    if (oauthPollTimer) clearTimeout(oauthPollTimer);
    oauthPollTimer = null;
  }

  // A pasted/clipboard text is accepted only as the callback (server-given redirect_uri) of THIS sign-in (same state).
  function oauthCallbackMatches(text, flowDoc) {
    const raw = String(text || "").trim();
    if (!flowDoc || !flowDoc.state || !flowDoc.redirect_uri || raw.length > 4096) return false;
    if (raw.indexOf(String(flowDoc.redirect_uri) + "?") !== 0) return false;
    try {
      const u = new URL(raw);
      return Boolean(u.searchParams.get("code")) && u.searchParams.get("state") === String(flowDoc.state);
    } catch (_e) {
      return false;
    }
  }

  async function onOAuthDone(prov, res) {
    stopOAuthPoll();
    const hint = (res.oauth && res.oauth.account_hint) || prov;
    S.oauthOpen = false;
    S.oauthFlow = null;
    S.oauthPasteDraft = "";
    S.keyDraft = "";
    S.oauthBusy = false;
    S.notice1Err = false;
    S.notice1 = tr("aio.c1.oauthDone", { hint: hint });
    S.wizardStep = 3;
    await loadStatus();
    if (S.doc && S.doc.config && S.doc.config.provider === prov) syncDraftFromDoc(S.doc);
    await fetchProviderModels(prov, true);
    if (typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
    }
    draw();
  }

  // Device code: poll every `interval` s until approved / expired; stops when the flow is replaced or the wizard closes.
  function scheduleOAuthPoll(flowDoc) {
    stopOAuthPoll();
    const sec = Math.max(2, Math.min(30, Number(flowDoc.interval) || 5));
    oauthPollTimer = setTimeout(async () => {
      oauthPollTimer = null;
      if (S.oauthFlow !== flowDoc || !S.wizardOpen) return;
      if (flowDoc.expiresAtMs && Date.now() > flowDoc.expiresAtMs) {
        flowDoc.expired = true;
        S.notice1Err = true;
        S.notice1 = tr("aio.c1.oauthExpired");
        draw();
        return;
      }
      const res = await apiJson("POST", "/api/gw/ai/oauth/complete", {
        provider: flowDoc.provider,
        state: flowDoc.state,
        code_or_url: "",
      });
      if (S.oauthFlow !== flowDoc) return;
      if (res && res.ok) {
        await onOAuthDone(flowDoc.provider, res);
        return;
      }
      const st = Number((res && res.status) || 0);
      if ((res && res.pending) || st === 0 || st >= 500) {
        scheduleOAuthPoll(flowDoc); // not approved yet / transient network error
        return;
      }
      flowDoc.expired = true;
      S.notice1Err = true;
      S.notice1 = (res && res.error) || tr("aio.c1.oauthExpired");
      draw();
    }, sec * 1000);
  }

  function onPanelReturn() {
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    const f = S.oauthFlow;
    if (S.wizardOpen && f && f.provider === "openai" && f.flow !== "device" && !S.oauthClipOffer) {
      S.oauthClipOffer = true;
      draw();
    }
  }
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("focus", onPanelReturn);
  }
  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", onPanelReturn);
  }

  /* ── 3-Step Popup Wizard Modal (1. Provider -> 2. Authorization -> 3. Model) ── */
  function buildWizardModal() {
    const doc = S.doc || {};
    const prov = S.selectedProvider;
    const supportsOAuth = OAUTH_PROVIDERS.indexOf(prov) >= 0;
    const oauthInfo = (doc.oauth && doc.oauth[prov]) || {};
    const oauthActive = Boolean(supportsOAuth && oauthInfo.connected && (oauthInfo.auth_mode === "oauth" || oauthInfo.method === "pkce"));

    const stepBadge = mk("span", {
      class: "w2-badge-104 w2-badge-104--accent",
      text: tr("aio.wiz.stepBadge", { step: S.wizardStep }),
    });

    const closeX = mk("button", {
      type: "button",
      class: "w2-wiz-x",
      title: tr("aio.wiz.close"),
      "aria-label": tr("aio.wiz.close"),
      text: "✕",
      onclick: closeWizard,
    });

    const canQueryNow = () =>
      prov === "ollama" ||
      oauthActive ||
      Boolean((doc.has_key && doc.has_key[prov]) || (doc.masked_keys && doc.masked_keys[prov])) ||
      Boolean(S.keyDraft && S.keyDraft.trim());

    const stepTabs = mk("div", { class: "w2-wiz-steps" }, [
      mk("button", {
        type: "button",
        class: "w2-wiz-step" + (S.wizardStep === 1 ? " is-active" : ""),
        text: tr("aio.wiz.s1"),
        onclick: () => {
          S.wizardStep = 1;
          draw();
        },
      }),
      mk("button", {
        type: "button",
        class: "w2-wiz-step" + (S.wizardStep === 2 ? " is-active" : ""),
        text: tr("aio.wiz.s2"),
        onclick: () => {
          S.wizardStep = 2;
          draw();
        },
      }),
      mk("button", {
        type: "button",
        class: "w2-wiz-step" + (S.wizardStep === 3 ? " is-active" : ""),
        text: tr("aio.wiz.s3"),
        disabled: !canQueryNow(),
        onclick: async () => {
          S.wizardStep = 3;
          draw();
          if (canQueryNow() && !S.liveModels[prov]) {
            await fetchProviderModels(prov, true);
          }
        },
      }),
    ]);

    /* Step 1 Pane: Provider */
    const activeProvObj = PROVIDERS.find((p) => p.id === prov) || PROVIDERS[0];
    const pills = mk(
      "div",
      { class: "w2-prov-pills", role: "group", "aria-label": tr("aio.wiz.s1") },
      PROVIDERS.map((p) =>
        mk("button", {
          type: "button",
          class: "w2-prov-pill" + (p.id === prov ? " is-active" : ""),
          text: p.label,
          disabled: p.id !== "openai",
          "aria-pressed": String(p.id === prov),
          onclick: () => selectProviderDraft(p.id),
        }, [p.id !== "openai" ? mk("span", { class: "w2-prov-soon", text: tr("aio.wiz.soon") }) : null])
      )
    );
    const pane1 = mk("div", { class: "w2-wiz-pane", hidden: S.wizardStep !== 1 }, [
      mk("p", { class: "w2-hint", text: tr("aio.wiz.provHint") }),
      pills,
      mk("div", { class: "w2-prov-desc-box", text: tr(activeProvObj.descKey) }),
    ]);

    /* Step 2 Pane: Authorization (API key OR genuine Codex/OAuth PKCE / Device Code) */
    async function beginOAuthStart(autoOpenWindow, forceFlow) {
      S.notice1 = "";
      stopOAuthPoll();
      const myGen = oauthStartGen;
      const myProv = prov;
      // OpenAI: device code by default (no localhost redirect to copy); «pkce» = the paste fallback
      const reqPayload = {
        provider: prov,
        flow: forceFlow || (prov === "gemini" || prov === "openai" ? "device" : "pkce"),
      };
      if (prov === "gemini") {
        reqPayload.client_id = S.oauthClientIdDraft;
        if (S.oauthClientSecDraft) reqPayload.client_secret = S.oauthClientSecDraft;
      }
      const res = await apiJson("POST", "/api/gw/ai/oauth/start", reqPayload);
      if (myGen !== oauthStartGen || S.selectedProvider !== myProv) return;
      if (res && res.ok) {
        const safeHref = sanitizeOAuthUrl(res.auth_url);
        if (prov !== "gemini" && res.auth_url && !safeHref) {
          S.notice1Err = true;
          S.notice1 = "Invalid OAuth client URL rejected";
          draw();
          return;
        }
        S.oauthOpen = true;
        S.oauthFlow = res;
        S.oauthPasteDraft = "";
        S.oauthClipOffer = false;
        S.oauthCopied = false;
        S.oauthBusy = false;
        S.notice1Err = false;
        if (prov === "openai" && res.flow === "device") {
          res.expiresAtMs = Date.now() + Math.max(60, Number(res.expires_in) || 900) * 1000;
          if (S.wizardOpen) scheduleOAuthPoll(res);
        } else if (autoOpenWindow && prov !== "gemini" && safeHref && typeof window.open === "function") {
          try {
            window.open(safeHref, "_blank", "noopener,noreferrer");
          } catch (_e) { /* popup blocked — user clicks link below */ }
        }
      } else {
        S.notice1Err = true;
        S.notice1 = (res && res.error) || "OAuth error";
        if (prov === "openai") {
          S.oauthOpen = true; // keep the panel: it offers «Other method (paste the address)»
          S.oauthFlow = null;
        }
      }
      draw();
    }

    async function pasteFromClipboard() {
      const flowDoc = S.oauthFlow;
      let text = "";
      try {
        text = await navigator.clipboard.readText();
      } catch (_e) {
        text = "";
      }
      if (S.oauthFlow !== flowDoc) return;
      if (!oauthCallbackMatches(text, flowDoc)) {
        S.notice1Err = true;
        S.notice1 = tr("aio.c1.oauthClipNo");
        draw();
        return;
      }
      S.oauthPasteDraft = String(text).trim();
      await finishOAuthFlow();
    }

    async function finishOAuthFlow() {
      const flowDoc = S.oauthFlow || {};
      if (S.oauthBusy) return;
      if (prov === "openrouter" && !String(S.oauthPasteDraft || "").trim()) {
        // OpenRouter returns to the panel's own callback (callback_url): the sign-in is finished there, no paste
        await loadStatus();
        const info = ((S.doc || {}).oauth || {}).openrouter || {};
        if (info.connected) {
          S.oauthOpen = false;
          S.oauthFlow = null;
          S.notice1Err = false;
          S.notice1 = tr("aio.c1.oauthDone", { hint: info.account_hint || prov });
          S.wizardStep = 3;
          await fetchProviderModels(prov, true);
          if (typeof CustomEvent === "function") window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
        } else {
          S.notice1Err = true;
          S.notice1 = tr("aio.c1.oauthNotYet");
        }
        draw();
        return;
      }
      const myGen = oauthStartGen;
      const myProv = prov;
      S.oauthBusy = true;
      let res = null;
      try {
        res = await apiJson("POST", "/api/gw/ai/oauth/complete", {
          provider: prov,
          state: flowDoc.state || "",
          code_or_url: S.oauthPasteDraft,
        });
      } finally {
        S.oauthBusy = false;
      }
      if (myGen !== oauthStartGen || S.selectedProvider !== myProv) return;
      if (res && res.ok) {
        await onOAuthDone(prov, res);
      } else {
        S.notice1Err = true;
        S.notice1 = (res && res.error) || "OAuth error";
        draw();
      }
    }

    const authKids = [];
    if (oauthActive) {
      authKids.push(
        mk("div", { class: "w2-oauth-bar" }, [
          mk("span", {
            class: "w2-oauth-bar__txt",
            text: tr("aio.c1.oauthConnected", { hint: oauthInfo.account_hint || prov }),
          }),
          mk("button", {
            type: "button",
            class: "w2-link-btn",
            text: tr("aio.c1.oauthDisconnect"),
            onclick: async () => {
              const res = await apiJson("POST", "/api/gw/ai/oauth/disconnect", { provider: prov });
              if (res && res.ok) {
                delete S.liveModels[prov];
                delete S.modelsQueried[prov];
                S.modelAuthError = null;
                S.notice1Err = false;
                S.notice1 = tr("aio.c1.oauthDisconnected");
                await loadStatus();
                if (typeof CustomEvent === "function") {
                  window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
                }
              } else {
                S.notice1Err = true;
                S.notice1 = (res && res.error) || "Error";
                draw();
              }
            },
          }),
        ])
      );
    } else if (prov !== "ollama") {
      const keyIn = mk("input", {
        type: "password",
        class: "w2-input w2-input--mono",
        placeholder: tr("aio.c1.keyPh"),
        value: S.keyDraft,
        autocomplete: "off",
        oninput: (ev) => {
          S.keyDraft = ev.target.value;
        },
        onkeydown: async (ev) => {
          if (ev.key === "Enter" && canQueryNow()) {
            ev.preventDefault();
            await fetchProviderModels(prov, false);
            S.wizardStep = 3;
            draw();
          }
        },
      });
      const headChildren = [mk("label", { class: "w2-field__lbl", text: tr("aio.c1.keyLbl") })];
      if (supportsOAuth) {
        headChildren.push(
          mk("button", {
            type: "button",
            class: "w2-link-btn",
            text: tr("aio.c1.oauthSignIn", { name: ({ openai: "ChatGPT", openrouter: "OpenRouter", gemini: "Google" })[prov] || "OAuth" }),
            onclick: async () => {
              if (prov === "gemini" && !S.oauthClientIdDraft) {
                S.oauthOpen = !S.oauthOpen;
                S.oauthFlow = null;
                draw();
                return;
              }
              await beginOAuthStart(true);
            },
          })
        );
      }
      authKids.push(mk("div", { class: "w2-field" }, [mk("div", { class: "w2-field__head" }, headChildren), keyIn]));
    }

    if (supportsOAuth && S.oauthOpen && !oauthActive) {
      const panelKids = [];
      const flowDoc = S.oauthFlow;
      if (prov === "gemini" && !flowDoc) {
        panelKids.push(
          mk("input", {
            type: "text",
            class: "w2-input w2-input--mono",
            placeholder: tr("aio.c1.oauthClientIdPh"),
            value: S.oauthClientIdDraft,
            autocomplete: "off",
            oninput: (ev) => {
              S.oauthClientIdDraft = ev.target.value;
            },
          }),
          mk("input", {
            type: "password",
            class: "w2-input w2-input--mono",
            placeholder: tr("aio.c1.oauthClientSecPh"),
            value: S.oauthClientSecDraft,
            autocomplete: "off",
            oninput: (ev) => {
              S.oauthClientSecDraft = ev.target.value;
            },
          }),
          mk("div", { class: "w2-oauth-row" }, [
            mk("button", {
              type: "button",
              class: "w2-btn w2-btn--primary",
              text: tr("aio.c1.oauthStartDevice"),
              onclick: () => beginOAuthStart(false),
            }),
            mk("button", {
              type: "button",
              class: "w2-btn",
              text: tr("aio.c1.oauthCancel"),
              onclick: () => {
                S.oauthOpen = false;
                S.oauthFlow = null;
                draw();
              },
            }),
          ])
        );
      } else if (prov === "openai" && flowDoc && flowDoc.flow === "device") {
        const verifyHref = sanitizeOAuthUrl(flowDoc.verification_url || flowDoc.auth_url);
        const codeTxt = String(flowDoc.user_code || "");
        const canCopy = typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText;
        panelKids.push(
          mk("div", { class: "w2-tok-banner" }, [
            mk("span", { text: tr("aio.c1.oauthOaDeviceLbl") }),
            mk("code", { class: "w2-tok-banner__code w2-tok-banner__code--big", text: codeTxt }),
          ])
        );
        const rowKids = [];
        if (canCopy) {
          rowKids.push(
            mk("button", {
              type: "button",
              class: "w2-btn",
              text: S.oauthCopied ? tr("aio.c1.oauthCopied") : tr("aio.c1.oauthCopy"),
              onclick: async () => {
                try {
                  await navigator.clipboard.writeText(codeTxt);
                  S.oauthCopied = true;
                } catch (_e) { /* clipboard blocked — the code is selectable */ }
                draw();
              },
            })
          );
        }
        if (verifyHref && !flowDoc.expired) {
          rowKids.push(
            mk("a", {
              class: "w2-btn w2-btn--primary",
              href: verifyHref,
              target: "_blank",
              rel: "noopener noreferrer",
              text: tr("aio.c1.oauthOaOpenPage"),
            })
          );
        }
        panelKids.push(mk("div", { class: "w2-oauth-row" }, rowKids));
        panelKids.push(
          mk("p", {
            class: "w2-oauth-hint",
            text: flowDoc.expired ? tr("aio.c1.oauthExpired") : tr("aio.c1.oauthOaWaiting"),
          }),
          mk("p", { class: "w2-oauth-hint", text: tr("aio.c1.oauthOaDeviceOffHint") })
        );
        const footKids = [];
        if (flowDoc.expired) {
          footKids.push(
            mk("button", {
              type: "button",
              class: "w2-btn w2-btn--primary",
              text: tr("aio.c1.oauthNewCode"),
              onclick: () => beginOAuthStart(false, "device"),
            })
          );
        }
        footKids.push(
          mk("button", {
            type: "button",
            class: "w2-btn",
            text: tr("aio.c1.oauthOtherWay"),
            onclick: () => beginOAuthStart(true, "pkce"),
          }),
          mk("button", {
            type: "button",
            class: "w2-btn",
            text: tr("aio.c1.oauthCancel"),
            onclick: () => {
              stopOAuthPoll();
              S.oauthOpen = false;
              S.oauthFlow = null;
              draw();
            },
          })
        );
        panelKids.push(mk("div", { class: "w2-oauth-row" }, footKids));
      } else if (prov === "openai" && !flowDoc) {
        // device-code start failed (e.g. turned off in ChatGPT): the error is in the notice; offer the paste method
        panelKids.push(
          mk("div", { class: "w2-oauth-row" }, [
            mk("button", {
              type: "button",
              class: "w2-btn w2-btn--primary",
              text: tr("aio.c1.oauthOtherWay"),
              onclick: () => beginOAuthStart(true, "pkce"),
            }),
            mk("button", {
              type: "button",
              class: "w2-btn",
              text: tr("aio.c1.oauthCancel"),
              onclick: () => {
                S.oauthOpen = false;
                draw();
              },
            }),
          ])
        );
      } else if (flowDoc) {
        const authHref = sanitizeOAuthUrl(flowDoc.auth_url);
        if (flowDoc.flow === "device" && flowDoc.user_code) {
          panelKids.push(
            mk("div", { class: "w2-tok-banner" }, [
              mk("span", { text: tr("aio.c1.oauthDeviceCodeLbl") }),
              mk("code", { class: "w2-tok-banner__code", text: String(flowDoc.user_code) }),
            ])
          );
        } else if (prov === "openai" || prov === "openrouter") {
          panelKids.push(
            mk("p", {
              class: "w2-oauth-hint",
              text: tr(prov === "openai" ? "aio.c1.oauthHintOpenai" : "aio.c1.oauthHintOpenrouter"),
            })
          );
        }
        if (authHref) {
          panelKids.push(
            mk("div", { class: "w2-oauth-row" }, [
              mk("a", {
                class: "w2-btn",
                href: authHref,
                target: "_blank",
                rel: "noopener noreferrer",
                text: tr("aio.c1.oauthOpenLink"),
              }),
            ])
          );
        }
        if (flowDoc.flow !== "device") {
          panelKids.push(
            mk("input", {
              type: "text",
              class: "w2-input w2-input--mono",
              placeholder: tr("aio.c1.oauthPastePh"),
              value: S.oauthPasteDraft,
              autocomplete: "off",
              oninput: (ev) => {
                S.oauthPasteDraft = ev.target.value;
                // a valid callback address of THIS sign-in completes it at once — no «Complete sign-in» click
                if (prov === "openai" && oauthCallbackMatches(S.oauthPasteDraft, flowDoc)) finishOAuthFlow();
              },
            })
          );
          if (prov === "openai" && typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.readText) {
            panelKids.push(
              mk("div", { class: "w2-oauth-row" }, [
                mk("button", {
                  type: "button",
                  class: S.oauthClipOffer ? "w2-btn w2-btn--primary" : "w2-btn",
                  text: tr("aio.c1.oauthPasteClip"),
                  onclick: pasteFromClipboard,
                }),
              ])
            );
          }
        }
        panelKids.push(
          mk("div", { class: "w2-oauth-row" }, [
            mk("button", {
              type: "button",
              class: "w2-btn w2-btn--primary",
              text: flowDoc.flow === "device" ? tr("aio.c1.oauthDevicePoll") : tr("aio.c1.oauthFinish"),
              onclick: finishOAuthFlow,
            }),
            mk("button", {
              type: "button",
              class: "w2-btn",
              text: tr("aio.c1.oauthCancel"),
              onclick: () => {
                stopOAuthPoll();
                S.oauthOpen = false;
                S.oauthFlow = null;
                S.oauthPasteDraft = "";
                draw();
              },
            }),
          ])
        );
      }
      authKids.push(mk("div", { class: "w2-oauth-panel" }, panelKids));
    }

    if (prov === "ollama" || prov === "openrouter") {
      const urlIn = mk("input", {
        type: "url",
        class: "w2-input w2-input--mono",
        placeholder: defaultUrlFor(prov) || tr("aio.c1.urlPh"),
        value: S.urlDraft,
        oninput: (ev) => {
          S.urlDraft = ev.target.value;
        },
      });
      authKids.push(mk("div", { class: "w2-field" }, [mk("label", { class: "w2-field__lbl", text: tr("aio.c1.urlLbl") }), urlIn]));
    }

    const pane2 = mk("div", { class: "w2-wiz-pane", hidden: S.wizardStep !== 2 }, authKids);

    /* Step 3 Pane: Model (queried AFTER auth, showing ★ rating and $ price badge) */
    const authReady = providerIsAuthenticated(prov, doc) || Boolean(S.keyDraft && S.keyDraft.trim());
    const mOpts = authReady ? modelsForProvider(prov) : [];
    const pane3Kids = [];
    const refreshBtn = mk("button", {
      type: "button",
      class: "w2-link-btn",
      disabled: S.modelsFetching || !canQueryNow(),
      text: tr(authReady && mOpts.length ? "aio.c1.refreshModels" : "aio.c1.queryModels"),
      onclick: async () => {
        await fetchProviderModels(prov, false);
      },
    });
    pane3Kids.push(mk("div", { class: "w2-field__head" }, [mk("label", { class: "w2-field__lbl", text: tr("aio.c1.modelLbl") }), refreshBtn]));

    if (!authReady) {
      const phText = tr(prov === "ollama" ? "aio.c1.needOllamaPh" : "aio.c1.needAuthPh");
      pane3Kids.push(mk("select", { class: "w2-select", disabled: true }, [mk("option", { value: "", text: phText })]));
    } else if (!mOpts.length) {
      pane3Kids.push(mk("select", { class: "w2-select", disabled: true }, [mk("option", { value: "", text: tr("aio.c1.noModelsOllama") })]));
    } else {
      if (mOpts.indexOf(S.selectedModel) < 0) S.selectedModel = mOpts[0];
      const modelSel = mk(
        "select",
        {
          class: "w2-select",
          onchange: (ev) => {
            S.selectedModel = ev.target.value;
            draw();
          },
        },
        mOpts.map((m) => mk("option", { value: m, text: formatModelOptionLabel(prov, m, oauthActive) }))
      );
      modelSel.value = S.selectedModel;
      if (mOpts.length > 12) pane3Kids.push(modelSel);

      const cardsBox = mk("div", { class: "w2-model-list" });
      mOpts.forEach((m) => {
        const meta = getModelMeta(prov, m, oauthActive);
        cardsBox.appendChild(
          mk(
            "button",
            {
              type: "button",
              "aria-pressed": String(m === S.selectedModel),
              class: "w2-model-row" + (m === S.selectedModel ? " is-active" : ""),
              onclick: () => {
                S.selectedModel = m;
                draw();
              },
            },
            [
              mk("span", { class: "w2-model-row__id", text: m }),
              mk("span", { class: "w2-model-row__badges" }, [
                mk("span", { class: "w2-b1-tag w2-b1-tag--stars", text: starsText(meta.stars), title: tr("aio.rating." + (meta.stars || "unknown")) }),
                mk("span", { class: "w2-b1-tag w2-b1-tag--cost", text: formatModelPrice(meta) }),
              ]),
            ]
          )
        );
      });
      pane3Kids.push(cardsBox);
      const selMeta = getModelMeta(prov, S.selectedModel, oauthActive);
      pane3Kids.push(
        mk("div", {
          class: "w2-model-meta",
          text: tr("aio.c1.metaBar", { task: tr("aio.rating." + (selMeta.stars || "unknown")) }),
        })
      );
    }
    const pane3 = mk("div", { class: "w2-wiz-pane", hidden: S.wizardStep !== 3 }, pane3Kids);

    const noticeEl = S.notice1
      ? mk("div", { class: "w2-notice" + (S.notice1Err ? " w2-notice--err" : ""), text: S.notice1 })
      : null;

    const btnLeft = mk("button", {
      type: "button",
      class: "w2-btn",
      text: S.wizardStep === 1 ? tr("aio.c1.oauthCancel") : tr("aio.wiz.back"),
      onclick: () => {
        if (S.wizardStep === 1) {
          closeWizard();
        } else {
          S.wizardStep -= 1;
          draw();
        }
      },
    });

    const btnRight =
      S.wizardStep === 3
        ? mk("button", {
            type: "button",
            class: "w2-btn w2-btn--primary",
            disabled: !S.selectedModel || !authReady || S.modelsFetching,
            text: tr("aio.c1.btnSave"),
            onclick: async () => {
              btnRight.disabled = true;
              const saveBody = {
                provider: S.selectedProvider,
                model: S.selectedModel,
                base_url: oauthActive ? "" : S.urlDraft,
              };
              if (!oauthActive) {
                saveBody.api_key = S.keyDraft;
              }
              const res = await apiJson("PUT", "/api/gw/ai/config", saveBody);
              btnRight.disabled = false;
              if (res && res.ok) {
                S.wizardOpen = false;
                S.notice1Err = false;
                S.notice1 = tr("aio.c1.savedOk");
                await loadStatus();
                if (typeof CustomEvent === "function") {
                  window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
                }
              } else {
                S.notice1Err = true;
                S.notice1 = (res && res.error) || "Save failed";
                draw();
              }
            },
          })
        : mk("button", {
            type: "button",
            class: "w2-btn w2-btn--primary",
            text: tr("aio.wiz.next"),
            disabled: S.wizardStep === 2 && !canQueryNow(),
            onclick: async () => {
              if (S.wizardStep === 1) {
                S.wizardStep = 2;
                draw();
              } else if (S.wizardStep === 2) {
                if (canQueryNow()) {
                  await fetchProviderModels(prov, true);
                }
                S.wizardStep = 3;
                draw();
              }
            },
          });

    const dlg = mk("section", { class: "gx-card w2-wiz-dlg w2-card-eq", role: "dialog", "aria-modal": "true" }, [
      mk("div", { class: "w2-card-eq__head" }, [
        mk("h3", { class: "w2-card-eq__title", text: tr("aio.wiz.title") }),
        mk("div", { class: "w2-wiz-head__right" }, [stepBadge, closeX]),
      ]),
      stepTabs,
      mk("div", { class: "w2-card-eq__body" }, [pane1, pane2, pane3, noticeEl]),
      mk("div", { class: "w2-card__foot--2col" }, [btnLeft, btnRight]),
    ]);

    return mk(
      "div",
      {
        class: "w2-wiz-backdrop",
        hidden: !S.wizardOpen,
        onclick: (ev) => {
          if (ev.target && ev.target.classList && ev.target.classList.contains("w2-wiz-backdrop")) {
            closeWizard();
          }
        },
      },
      [dlg]
    );
  }

  /* ── SQLite ai_memory.db Inspector Modal ── */
  let memoryDialog = null;
  const memoryOpener = () => S.host && S.host.querySelector(".w2-mem-bar__acts button");

  function memorySections() {
    const doc = S.doc || {};
    const mem = doc.memory || { size_bytes: 0, episodes: 0, facts: 0, context_tokens: 0 };
    const facts = Array.isArray(doc.memory_facts) ? doc.memory_facts : [];
    const results = Array.isArray(doc.memory_results) ? doc.memory_results : [];
    const recent = Array.isArray(doc.history) ? doc.history : [];
    const kb = Math.max(0, Math.round(Number(mem.size_bytes || 0) / 1024));

    const summary = [
      kvRow(
        tr("aio.c3.memK"),
        tr("aio.c3.memV", {
          kb: kb,
          ep: (mem.episodes || 0) + (mem.monthlies || 0),
          facts: mem.facts || facts.length || 0,
          tok: mem.context_tokens || 0,
        }),
        false
      ),
      mk("p", { class: "w2-hint", text: tr("aio.mem.policy", { recent: mem.hot_window || 12, limit: mem.history_token_limit || 6000, days: mem.retention_days || 30, summaries: mem.summary_retention_days || 180 }) }),
    ];
    const bodyKids = [];

    if (results.length > 0) {
      const resList = mk("div", { class: "w2-mem-list" });
      results.forEach((r) => {
        resList.appendChild(mk("div", { class: "w2-mem-item", text: String(r.snippet || r.text || r.value || "") }));
      });
      bodyKids.push(mk("div", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.mem.resultsLbl") }), resList]));
    }

    const factsList = mk("div", { class: "w2-mem-list" });
    if (!facts.length) {
      factsList.appendChild(mk("div", { class: "w2-mem-item", text: tr("aio.mem.factsEmpty") }));
    } else {
      facts.forEach((f) => {
        const line = (f.key ? f.key + ": " : "") + (f.value || f.fact || "");
        factsList.appendChild(mk("div", { class: "w2-mem-item", text: line }));
      });
    }
    bodyKids.push(mk("div", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.mem.factsLbl") }), factsList]));

    const recentList = mk("div", { class: "w2-mem-list" });
    if (!recent.length) {
      recentList.appendChild(mk("div", { class: "w2-mem-item", text: tr("aio.mem.recentEmpty") }));
    } else {
      recent.slice(-6).forEach((m) => {
        const txt = String(m.content || m.text || "");
        recentList.appendChild(mk("div", { class: "w2-mem-item", text: "[" + (m.role || "ai") + "] " + txt }));
      });
    }
    bodyKids.push(mk("div", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.mem.recentLbl") }), recentList]));

    return { summary, bodyKids };
  }

  function openMemoryDialog() {
    if (memoryDialog) return;
    const K = window.KaskadPanel;
    const summary = mk("div", { class: "w2-card-eq__body" });
    const lists = mk("div", { class: "w2-card-eq__body" });
    const searchIn = mk("input", {
      type: "text", class: "w2-input", placeholder: tr("aio.mem.searchPh"),
      "aria-label": tr("aio.mem.searchPh"), value: S.memSearchDraft,
      oninput: (ev) => { S.memSearchDraft = ev.target.value; },
    });
    const searchBtn = mk("button", {
      type: "submit", class: "w2-btn w2-btn--primary", text: tr("aio.mem.searchBtn"),
    });
    const search = mk("form", {
      class: "w2-mem-search",
      onsubmit: async (ev) => {
        ev.preventDefault();
        if (searchBtn.disabled) return;
        searchBtn.disabled = true;
        searchIn.focus({ preventScroll: true });
        try {
          const res = await loadStatus(S.memSearchDraft.trim());
          if (!res.ok && search.isConnected) K.toast(res.error || tr("aio.usage.failed"), "", "danger");
        } finally {
          searchBtn.disabled = false;
        }
      },
    }, [searchIn, searchBtn]);
    const dialog = K.openDialog({
      title: tr("aio.mem.title"), size: "620px",
      blocks: [mk("div", { class: "w2-card-eq__body" }, [summary, search, lists])],
      // The operator card may have been replaced by a status refresh while the inspector was open.
      returnFocus: memoryOpener,
      onClose: () => { memoryDialog = null; },
    });
    memoryDialog = {
      close: dialog.close,
      refresh() {
        const sections = memorySections();
        summary.replaceChildren(...sections.summary);
        lists.replaceChildren(...sections.bodyKids);
      },
    };
    memoryDialog.refresh();
    const btnClear = mk("button", {
      type: "button",
      class: "w2-btn w2-btn--danger",
      text: tr("aio.c3.btnClearMem"),
      onclick: async () => {
        if (!window.confirm(tr("aio.mem.confirm"))) return;
        btnClear.disabled = true;
        const res = await apiJson("POST", "/api/gw/ai/memory/clear", { keep_facts: false });
        btnClear.disabled = false;
        if (!res.ok) { window.KaskadPanel.toast(res.error || tr("aio.usage.failed"), "", "danger"); return; }
        dialog.close();
        S.memSearchDraft = "";
        S.notice3 = tr("aio.c3.memCleared");
        await loadStatus();
        if (typeof CustomEvent === "function") {
          window.dispatchEvent(new CustomEvent("kaskad:ai-updated",{detail:{memoryCleared:true}}));
        }
      },
    });

    const btnClose = mk("button", {
      type: "button", class: "w2-btn w2-btn--primary", text: tr("aio.mem.close"),
      onclick: () => dialog.close(),
    });
    dialog.setFoot([btnClear, btnClose]);
  }

  /* ── Card 1 (Concept B1): Panel AI Operator + Modes + ai_memory.db ── */
  function quotaDialog(day, month) {
    const K = window.KaskadPanel;
    const input = (value, min, max) => mk("input", {
      class: "w2-input", type: "number", value, min, max, step: 1, inputmode: "numeric",
      required: min > 0, placeholder: min ? "" : tr("aio.usage.unlimited"),
    });
    const daily = input(day, 1000, 50000000);
    const monthly = input(month || "", 0, 1550000000);
    const note = mk("p", { class: "w2-notice w2-notice--err", role: "alert", hidden: true });
    const field = (id, ctrl) => mk("label", { class: "w2-field" }, [
      mk("span", { class: "w2-field__lbl", text: tr(id) }), ctrl,
    ]);
    const form = mk("form", { class: "w2-quota" }, [
      field("aio.usage.daily", daily), field("aio.usage.monthly", monthly),
      mk("p", { class: "w2-hint", text: tr("aio.usage.hint") }), note,
    ]);
    const d = K.openDialog({ title: tr("aio.usage.title"), size: "md", blocks: [form] });
    const save = K.U.btn(tr("aio.c1.btnSave"), "primary", () => form.requestSubmit(), { md: true });
    d.setFoot([K.U.btn(tr("aio.c1.oauthCancel"), "tertiary", () => d.close(), { md: true }), save]);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (save.disabled || !form.reportValidity()) return;
      note.hidden = true;
      save.disabled = true;
      const res = await apiJson("PUT", "/api/gw/ai/config", {
        daily_token_limit: daily.valueAsNumber, monthly_token_limit: monthly.value === "" ? 0 : monthly.valueAsNumber,
      });
      save.disabled = false;
      if (!res.ok) { note.textContent = res.error || tr("aio.usage.failed"); note.hidden = false; return; }
      d.close();
      await loadStatus();
      window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
    });
  }

  function usageCard(budget, cfg) {
    const month = budget.month || { used: 0, limit: cfg.monthly_token_limit || 0 };
    const nf = new Intl.NumberFormat(detectLang() === "ru" ? "ru-RU" : "en-US");
    const fmt = (n) => nf.format(Number(n || 0));
    function period(label, item) {
      const used = Number(item.used || 0), cap = Number(item.limit || 0);
      const pct = cap > 0 ? Math.min(100, used * 100 / cap) : 0;
      const reached = cap && used >= cap;
      const line = mk("div", { class: "w2-usage__line" }, [
        mk("span", { text: tr(label) }),
        mk("span", { class: "w2-usage__count" }, [
          mk("strong", { text: fmt(used) }), mk("span", { text: cap ? " / " + fmt(cap) : " · " + tr("aio.usage.unlimited") }),
        ]),
      ]);
      if (!cap) return line;
      const text = reached ? tr("aio.usage.reached") : tr("aio.usage.remaining", { n: fmt(cap - used) });
      return mk("div", { class: "w2-usage__period" + (reached ? " is-full" : "") }, [
        line, buildSvgMeter(pct, pct >= 85),
        mk("div", { class: "w2-usage__line w2-hint" }, [
          mk("span", { text }), mk("span", { text: nf.format(Math.floor(pct * 10) / 10) + "%" }),
        ]),
      ]);
    }
    return mk("section", { class: "w2-usage" }, [
      mk("div", { class: "w2-usage__line" }, [
        mk("strong", { text: tr("aio.c3.budgetK") }),
        mk("button", { type: "button", class: "w2-btn", text: tr("aio.usage.edit"), onclick: () => quotaDialog(budget.limit, month.limit) }),
      ]),
      period("aio.usage.today", budget), period("aio.usage.month", month),
    ]);
  }

  // Keep disclosure state through status refreshes. Toggling must not replace the form or its draft.
  const expandedCards = new Set();

  function settingsCard(id, title, badge, body, footer) {
    const prefix = "aio-" + id;
    body.id = prefix + "-body";
    footer.id = prefix + "-actions";
    const icon = window.KaskadPanel && window.KaskadPanel.icon;
    const symbol = { assistant: "cpu", clients: "plug-connection", voice: "smartphone" }[id];
    const toggle = mk("button", {
      class: "w2-aio-toggle", type: "button", "aria-controls": body.id + " " + footer.id,
      onclick: () => setOpen(!expandedCards.has(id)),
    }, [mk("span", { class: "w2-aio-symbol", "aria-hidden": "true" }, [icon ? icon(symbol, 20) : null]),
      mk("span", { text: title }), badge, mk("span", { class: "w2-aio-arrow", "aria-hidden": "true" })]);
    function setOpen(on) {
      if (on) expandedCards.add(id);
      else expandedCards.delete(id);
      toggle.setAttribute("aria-expanded", String(on));
      body.hidden = footer.hidden = !on;
    }
    setOpen(expandedCards.has(id));
    return mk("section", { class: "gx-card w2-b1-card w2-card-eq" }, [
      mk("h3", { class: "w2-card-eq__title" }, [toggle]), body, footer,
    ]);
  }

  function buildOperatorCard() {
    const doc = S.doc || {};
    const cfg = doc.config || {};
    const isConfigured = Boolean(doc.configured);
    const activeProv = cfg.provider || S.selectedProvider || "gemini";
    const activeModel = cfg.model || S.selectedModel || "";
    const curMode = MODE_LABEL_KEY[cfg.mode] ? cfg.mode : "operator";
    const budget = doc.budget || { used: 0, limit: cfg.daily_token_limit || 2000000, percent: 0 };
    const mem = doc.memory || { size_bytes: 0, episodes: 0, facts: 0, context_tokens: 0 };
    const memEnabled = cfg.memory_enabled !== false && mem.enabled !== false;
    const rb = doc.rollback;
    const lastStep = doc.last_step;

    const oaInfo = (doc.oauth && doc.oauth[activeProv]) || {};
    const isOAuth = Boolean(oaInfo.connected && (oaInfo.auth_mode === "oauth" || oaInfo.method === "pkce"));
    const meta = getModelMeta(activeProv, activeModel, isOAuth);

    const authError = isConfigured && S.modelAuthError && S.modelAuthError.provider === activeProv
      ? S.modelAuthError.message : "";
    const badge = mk("span", {
      class: "w2-badge-104" + (isConfigured && !authError ? " w2-badge-104--ok" : ""),
      text: authError ? tr("aio.c1.badgeAuth") : isConfigured ? tr("aio.c1.badgeOn") : tr("aio.c1.badgeOff"),
    });

    const summaryTags = [];
    if (isConfigured && activeModel) {
      const modelLabel = providerLabel(activeProv) + " · " + activeModel;
      summaryTags.push(mk("span", { class: "w2-b1-model-pill", text: modelLabel, title: modelLabel }));
      summaryTags.push(mk("span", { class: "w2-b1-tag w2-b1-tag--stars", text: starsText(meta.stars), title: tr("aio.rating." + (meta.stars || "unknown")) }));
      summaryTags.push(mk("span", { class: "w2-b1-tag w2-b1-tag--cost", title: formatModelPrice(meta), text: formatCostBadge(meta) }));
    } else {
      summaryTags.push(mk("span", { class: "w2-b1-model-pill", text: tr("aio.c1.unconfPill") }));
    }

    const btnOpenWiz = mk("button", {
      type: "button",
      class: "w2-btn w2-btn--primary",
      text: tr(isConfigured ? "aio.c1.btnChangeModel" : "aio.c1.btnBind"),
      onclick: () => openWizard(1),
    });

    const summaryBar = mk("div", { class: "w2-b1-summary" }, [
      mk("div", { class: "w2-b1-summary__main" }, summaryTags),
      mk("div", { class: "w2-b1-summary__acts" }, [btnOpenWiz]),
    ]);

    const route = doc.route || {};
    const cleanExit = cleanExitLabel(route.exit_label);
    let routeTxt = "—";
    if (route.via === "direct") routeTxt = tr("aio.c1.routeDirect");
    else if (route.via === "unavailable") routeTxt = tr("aio.c1.routeUnavailable");
    else if (route.via === "exit" && cleanExit) routeTxt = tr("aio.c1.routeExit", { exit: cleanExit });
    else if (route.via === "proxy" || route.via === "custom" || route.via === "exit") routeTxt = tr("aio.c1.routeProxy");

    // Save before sign-in and model discovery. All requests, including OAuth,
    // must use the same server-side setting, even when the wizard is cancelled.
    function routeSwitch(local) {
      const field = local ? "ollama_use_proxy" : "cloud_use_proxy";
      const useProxy = local ? Boolean(cfg[field]) : cfg[field] !== false;
      return mk("label", { class: "w2-chk-row" }, [
        mk("input", {
          type: "checkbox", name: field, checked: useProxy, disabled: !doc.config,
          onchange: async (ev) => {
            const input = ev.target;
            input.disabled = true;
            const res = await apiJson("PUT", "/api/gw/ai/config", { [field]: input.checked });
            if (!res.ok) {
              input.checked = useProxy;
              return configError(res);
            }
            S.notice1 = "";
            const fresh = await loadStatus(null, false);
            if (!fresh.ok) {
              cfg[field] = input.checked;
              doc.route = {};
              configError(fresh);
            }
            if (typeof CustomEvent === "function") window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
          },
        }),
        mk("span", { text: tr(local ? "aio.c1.ollamaProxy" : "aio.c1.cloudProxy") }),
      ]);
    }

    /* 3 Equal-Height Autonomy Mode Cards */
    const modeCards = mk(
      "div",
      { class: "w2-mode-grid", role: "radiogroup", "aria-label": tr("aio.c3.modesLbl") },
      MODES.map((m) =>
        mk(
          "button",
          {
            type: "button",
            class: "w2-mode-card" + (m === curMode ? " is-active" : ""),
            role: "radio",
            "aria-checked": m === curMode ? "true" : "false",
            onclick: async () => {
              if (m === curMode) return;
              if (m === "autopilot" && !(await window.KaskadPanel.confirmDialog({
                title: tr("aio.mode.autoTitle"), text: tr("aio.mode.confirmAuto"), okLabel: tr("aio.mode.enableAuto"),
              }))) return;
              const result = await apiJson("PUT", "/api/gw/ai/config", { mode: m });
              if (!result.ok) return configError(result);
              await loadStatus();
              if (typeof CustomEvent === "function") {
                window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
              }
            },
          },
          [
            mk("span", { class: "w2-mode-card__t", text: tr(MODE_LABEL_KEY[m]) }),
            mk("span", { class: "w2-mode-card__d", text: tr(MODE_DESC_KEY[m]) }),
          ]
        )
      )
    );

    /* SQLite ai_memory.db Toggle & Inspector */
    const kb = Math.max(0, Math.round(Number(mem.size_bytes || 0) / 1024));
    const memChk = mk("input", {
      type: "checkbox",
      checked: memEnabled,
      onchange: async (ev) => {
        ev.target.disabled = true;
        const res = await apiJson("PUT", "/api/gw/ai/config", { memory_enabled: Boolean(ev.target.checked) });
        ev.target.disabled = false;
        if (!res.ok) {
          ev.target.checked = memEnabled;
          window.KaskadPanel.toast(res.error || tr("aio.usage.failed"), "", "danger");
          return;
        }
        await loadStatus();
        if (typeof CustomEvent === "function") {
          window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
        }
      },
    });

    const memBar = mk("div", { class: "w2-mem-bar" }, [
      mk("div", { class: "w2-mem-bar__info" }, [
        mk("label", { class: "w2-chk-row" }, [
          memChk,
          mk("span", { text: tr(memEnabled ? "aio.c3.memToggleOn" : "aio.c3.memToggleOff") }),
        ]),
        mk("span", {
          class: "w2-hint",
          text: tr("aio.c3.memV", {
            kb: kb,
            ep: (mem.episodes || 0) + (mem.monthlies || 0),
            facts: mem.facts || 0,
            tok: mem.context_tokens || 0,
          }),
        }),
      ]),
      mk("div", { class: "w2-mem-bar__acts" }, [
        mk("button", {
          type: "button",
          class: "w2-btn",
          text: tr("aio.c3.btnInspectMem"),
          onclick: openMemoryDialog,
        }),
      ]),
    ]);

    const lastTxt = (lastStep && lastStep.summary) || tr("aio.c3.lastNone");

    const bodyKids = [
      authError ? mk("div", { class: "w2-notice w2-notice--err", text: authError }) : null,
      summaryBar,
      kvRow(tr("aio.c1.routeK"), routeTxt, false),
      activeProv === "ollama" ? routeSwitch(true) : null,
      routeSwitch(false),
      mk("div", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.c3.modesLbl") }), modeCards]),
      memBar,
      usageCard(budget, cfg),
      kvRow(tr("aio.c3.lastK"), lastTxt, true),
    ];

    if (S.notice1 && !S.wizardOpen && (!authError || (S.notice1Err && S.notice1 !== authError))) {
      bodyKids.push(mk("div", { class: "w2-notice" + (S.notice1Err ? " w2-notice--err" : ""), text: S.notice1 }));
    }
    if (S.notice3) {
      bodyKids.push(mk("div", { class: "w2-notice", text: S.notice3 }));
    }

    const btnLeft = rb
      ? mk("button", {
          type: "button",
          class: "w2-btn",
          text: tr("aio.c3.btnRollback"),
          onclick: async () => {
            const res = await apiJson("POST", "/api/gw/ai/rollback", {
              rollback_id: rb && rb.id,
              lang: detectLang(),
            });
            S.notice3 = (res && (res.reply || res.error)) || "";
            await loadStatus();
          },
        })
      : mk("button", {
          type: "button",
          class: "w2-btn",
          disabled: !isConfigured,
          text: tr("aio.c1.btnTest"),
          onclick: async () => {
            const owner = S.host;
            const res = await apiJson("POST", "/api/gw/ai/test", {
              provider: activeProv,
              model: activeModel,
            });
            if (owner !== S.host) return;
            if (res && res.ok) {
              S.modelAuthError = null;
              if (Array.isArray(res.models) && res.models.length) {
                S.liveModels[activeProv] = res.models;
              }
              if (res.model_meta && typeof res.model_meta === "object") {
                S.liveModelMeta[activeProv] = Object.assign({}, S.liveModelMeta[activeProv] || {}, res.model_meta);
              }
              S.notice1Err = false;
              S.notice1 = tr("aio.c1.testOk", { ms: res.latency_ms || 1, count: (res.models || [1]).length });
            } else if (res && res.code === "ai_auth_required") {
              S.modelAuthError = { provider: activeProv, message: res.error };
              S.notice1 = "";
              delete S.liveModels[activeProv];
            } else {
              S.notice1Err = true;
              S.notice1 = (res && res.error) || "Connection failed";
            }
            await loadStatus(null, false);
            if (typeof CustomEvent === "function") window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
          },
        });

    const btnRight = mk("button", {
      type: "button",
      class: "w2-btn w2-btn--primary",
      text: tr(isConfigured ? "aio.c1.btnChangeModel" : "aio.c1.btnBind"),
      onclick: () => openWizard(1),
    });

    return settingsCard("assistant", tr("aio.c1.title"), badge,
      mk("div", { class: "w2-card-eq__body" }, bodyKids),
      mk("div", { class: "w2-card__foot--2col" }, [btnLeft, btnRight])
    );
  }

  /* ── Card 2 (Concept B1): External MCP Clients (3-Step Diagram + Scroll-Safe Table) ── */
  function configError(result) {
    S.notice1Err = true;
    S.notice1 = result.error || tr("aio.usage.failed");
    if (window.KaskadPanel && window.KaskadPanel.toast) window.KaskadPanel.toast(S.notice1, "", "danger");
    draw();
  }

  function buildMcpCard() {
    const mcp = (S.doc && S.doc.mcp) || {};
    const tokens = Array.isArray(mcp.tokens) ? mcp.tokens : [];
    const mcpPath = resolveApiUrl("api/v1/mcp");
    const badge = mk("span", {
      class: "w2-badge-104 w2-badge-104--accent",
      text: tr("aio.c2.badgeTools", { count: Number.isInteger(mcp.tools_count) ? mcp.tools_count : "—" }),
    });

    const endpoint = window.location && window.location.href && typeof URL === "function" ? new URL(mcpPath, window.location.href).href : mcpPath;
    const moveTo = (step) => {
      S.mcpStepActive = step;
      draw();
      const target = S.host && S.host.querySelector && S.host.querySelector(step === 3 ? ".w2-mcp-table-wrap" :
        step === 2 ? ".w2-mcp-address" : ".w2-mcp-scope");
      if (target) {
        target.focus({ preventScroll: true });
        target.scrollIntoView({ block: "center" });
      }
    };
    const copyMcpConfig = async () => {
      if (!S.issuedTokenOnce) {
        S.notice2Err = true;
        S.notice2 = tr("aio.c2.needToken");
        moveTo(1);
        return;
      }
      const owner = S.host;
      const fullUrl = endpoint;
      const snippet = JSON.stringify(
        {
          mcpServers: {
            kaskad: {
              url: fullUrl,
              headers: { Authorization: "Bearer " + S.issuedTokenOnce },
            },
          },
        },
        null,
        2
      );
      let copied = false;
      try {
        await navigator.clipboard.writeText(snippet);
        copied = true;
      } catch (_e) { /* no permission or insecure origin */ }
      if (owner !== S.host || !S.issuedTokenOnce) return;
      S.notice2Err = !copied;
      S.notice2 = tr(copied ? "aio.c2.copied" : "aio.c2.copyFailed");
      moveTo(2);
    };

    const flowDiagram = mk("div", { class: "w2-mcp-flow" }, [
      mk(
        "button",
        {
          type: "button",
          class: "w2-mcp-step" + (S.mcpStepActive === 1 ? " is-active" : ""),
          onclick: () => {
            S.notice2Err = false;
            S.notice2 = "";
            moveTo(1);
          },
        },
        [mk("span", { class: "w2-mcp-step__t", text: tr("aio.c2.step1T") }), mk("span", { class: "w2-mcp-step__d", text: tr("aio.c2.step1D") })]
      ),
      mk(
        "button",
        {
          type: "button",
          class: "w2-mcp-step" + (S.mcpStepActive === 2 ? " is-active" : ""),
          onclick: () => {
            S.mcpStepActive = 2;
            copyMcpConfig();
          },
        },
        [mk("span", { class: "w2-mcp-step__t", text: tr("aio.c2.step2T") }), mk("span", { class: "w2-mcp-step__d", text: tr("aio.c2.step2D") })]
      ),
      mk(
        "button",
        {
          type: "button",
          class: "w2-mcp-step" + (S.mcpStepActive === 3 ? " is-active" : ""),
          onclick: () => {
            S.notice2Err = false;
            S.notice2 = "";
            moveTo(3);
          },
        },
        [mk("span", { class: "w2-mcp-step__t", text: tr("aio.c2.step3T") }), mk("span", { class: "w2-mcp-step__d", text: tr("aio.c2.step3D") })]
      ),
    ]);

    const scopeSel = mk(
      "select",
      {
        class: "w2-select",
        onchange: (ev) => {
          S.newTokenScope = ev.target.value;
        },
      },
      [
        mk("option", { value: "mcp:read", text: tr("aio.c2.scopeRead") }),
        mk("option", { value: "users:write", text: tr("aio.c2.scopeUsers") }),
        mk("option", { value: "exits:write", text: tr("aio.c2.scopeExits") }),
        mk("option", { value: "mcp:operator", text: tr("aio.c2.scopeFull") }),
      ]
    );
    scopeSel.value = S.newTokenScope;
    scopeSel.className += " w2-mcp-scope";

    const bodyKids = [
      flowDiagram,
      mk("div", { class: "w2-kv-list" }, [
        mk("a", { class: "w2-link-btn", href: "#settings?tab=bot&open=mcp", text: tr("aio.c2.sshV", { count: mcp.ssh_keys_count || 0 }) }),
        mk("details", { class: "w2-mcp-address", tabindex: "-1", open: S.mcpStepActive === 2 }, [
          mk("summary", { text: tr("aio.c2.httpK") }),
          mk("input", { class: "w2-input w2-input--mono", readonly: true, value: endpoint,
            "aria-label": tr("aio.c2.httpK"), onclick: (ev) => ev.target.select() }),
        ]),
        kvRow(tr("aio.c2.auditK"), tr("aio.c2.auditV", { count: mcp.audit_7d || 0 }), false),
      ]),
      mk("label", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.c2.scopeK") }), scopeSel]),
      mk("label", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.c2.client") }),
        mk("input", { class: "w2-input", maxlength: 64, placeholder: "mcp-http", value: S.clientName,
          oninput: (ev) => { S.clientName = ev.target.value; } })]),
    ];

    if (S.issuedTokenOnce) {
      bodyKids.push(
        mk("div", { class: "w2-tok-banner" }, [
          mk("span", { text: tr("aio.c2.tokenOnce") }),
          mk("code", { class: "w2-tok-banner__code", text: S.issuedTokenOnce }),
        ])
      );
    }

    const tbody = mk("tbody");
    if (!tokens.length) {
      tbody.appendChild(
        mk("tr", {}, [mk("td", { colspan: "3", text: tr("aio.c2.emptyTokens") })])
      );
    } else {
      tokens.forEach((tk) => {
        const revBtn = mk("button", {
          type: "button",
          class: "w2-link-btn",
          text: tr("aio.c2.revoke"),
          onclick: async () => {
            const target = (tk.name || "MCP") + " · " + tk.masked + " · " + (tk.scopes || []).join(", ");
            if (!window.confirm(tr("aio.c2.confirmRevoke", { name: target }))) return;
            revBtn.disabled = true;
            const res = await apiJson("POST", "/api/gw/ai/tokens", { action: "revoke", id: tk.id });
            if (!res.ok || res.removed === false) {
              S.notice2Err = true;
              S.notice2 = res.error || tr("aio.c2.tokenFailed");
              draw();
              return;
            }
            if (tk.id === S.issuedTokenId || !S.issuedTokenId) clearMcpToken();
            await loadStatus();
          },
        });
        tbody.appendChild(
          mk("tr", {}, [
            mk("td", { class: "w2-kv-row__v--mono" }, [
              mk("strong", { text: tk.name || "MCP" }), mk("br"), tk.masked || "••••",
              mk("div", { class: tk.expired ? "w2-notice--err" : "w2-hint",
                text: tr(tk.expired ? "aio.c2.expired" : "aio.c2.active") })
            ]),
            mk("td", { text: (tk.scopes || []).join(", ") }),
            mk("td", { class: "w2-mcp-table__act" }, [revBtn]),
          ])
        );
      });
    }

    const tableWrap = mk("div", { class: "w2-mcp-table-wrap", tabindex: "-1" }, [
      mk("table", { class: "w2-mcp-table" }, [
        mk("thead", {}, [
          mk("tr", {}, [
            mk("th", { text: tr("aio.c2.colToken") }),
            mk("th", { text: tr("aio.c2.colScopes") }),
            mk("th", { class: "w2-mcp-table__act", text: tr("aio.c2.colAct") }),
          ]),
        ]),
        tbody,
      ]),
    ]);
    bodyKids.push(tableWrap);

    if (S.notice2) {
      bodyKids.splice(1, 0, mk("div", { class: S.notice2Err ? "w2-notice w2-notice--err" : "w2-notice", role: S.notice2Err ? "alert" : "status", text: S.notice2 }));
    }

    const btnIssue = mk("button", {
      type: "button",
      class: "w2-btn",
      text: tr("aio.c2.btnToken"),
      onclick: async () => {
        const owner = S.host;
        btnIssue.disabled = true;
        const res = await apiJson("POST", "/api/gw/ai/tokens", {
          action: "create",
          name: S.clientName.trim() || "mcp-http",
          scopes: [S.newTokenScope],
        });
        if (owner !== S.host) return;
        if (res && res.ok && res.created && res.created.token) {
          S.issuedTokenOnce = res.created.token;
          S.issuedTokenId = res.created.id || (res.created.item && res.created.item.id) || "";
          S.notice2Err = false;
          S.notice2 = "";
          S.mcpStepActive = 2;
          draw();
          await loadStatus();
        } else {
          S.notice2Err = true;
          S.notice2 = (res && res.error) || tr("aio.c2.tokenFailed");
          draw();
        }
      },
    });

    const btnCopy = mk("button", {
      type: "button",
      class: "w2-btn w2-btn--primary",
      text: tr("aio.c2.btnCopy"),
      onclick: copyMcpConfig,
    });

    return settingsCard("clients", tr("aio.c2.title"), badge,
      mk("div", { class: "w2-card-eq__body" }, bodyKids),
      mk("div", { class: "w2-card__foot--2col" }, [btnIssue, btnCopy])
    );
  }

  /* ── Card 3 (Concept B1): Telegram Bot & Voice Commands ── */
  function buildVoiceCard() {
    const cfg = (S.doc && S.doc.config) || {};
    const curVs = VS_LABEL_KEY[cfg.voice_scope] ? cfg.voice_scope : "safe";
    const vCap = (S.doc && S.doc.voice) || {};
    const bot = (S.doc && S.doc.bot) || {};
    const lastV = S.doc && S.doc.last_voice;

    const badge = mk("span", {
      class: "w2-badge-104" + (bot.configured ? " w2-badge-104--ok" : ""),
      text: bot.configured ? tr("aio.c4.badgeBot") : tr("aio.c4.badgeWeb"),
    });

    const vsSeg = mk(
      "div",
      { id: "voiceScopeSeg", class: "w2-seg3", role: "radiogroup", "aria-label": tr("aio.c4.scopeLbl") },
      VOICE_SCOPES.map((vs) =>
        mk("button", {
          type: "button",
          class: "w2-seg3__btn" + (vs === curVs ? " is-active" : ""),
          "data-voice-scope": vs,
          text: tr(VS_LABEL_KEY[vs]),
          onclick: async () => {
            const result = await apiJson("PUT", "/api/gw/ai/config", { voice_scope: vs });
            if (!result.ok) return configError(result);
            await loadStatus();
          },
        })
      )
    );

    const sttMap = {
      gemini: "Gemini Native Audio (.ogg / .webm)",
      groq: "Groq Whisper Large v3 Turbo",
      openai: vCap.chatgpt_dictation ? tr("aio.c4.sttChatGPT") : "OpenAI Whisper",
      custom: "Local / Custom Whisper STT",
    };
    const backendKey = vCap.backend || vCap.provider || "";
    const sttTxt = vCap.available ? (sttMap[backendKey] || backendKey || "Whisper STT") : tr(vCap.budget_exhausted ? "aio.c4.sttLimit" : "aio.c4.sttNone");
    const tgTxt = bot.configured ? tr("aio.c4.tgOn", { count: bot.admins_count || 1 }) : tr("aio.c4.tgOff");
    const lvTxt = lastV && lastV.text ? "«" + lastV.text + "»" : tr("aio.c4.lastVoiceNone");

    const btnDock = mk("button", {
      type: "button",
      class: "w2-btn w2-btn--primary",
      text: tr("aio.c4.btnOpenDock"),
      onclick: () => {
        if (window.KaskadAiPopup && typeof window.KaskadAiPopup.open === "function") {
          window.KaskadAiPopup.open();
        }
      },
    });

    const btnReset = mk("button", {
      type: "button",
      class: "w2-btn w2-btn--danger",
      text: tr("aio.c4.btnReset"),
      onclick: async () => {
        if (typeof window.confirm === "function" && !window.confirm(tr("aio.c4.resetConfirm"))) return;
        btnReset.disabled = true;
        const reset = await apiJson("POST", "/api/gw/ai/reset", { clear_memory: false });
        btnReset.disabled = false;
        if (!reset.ok) return configError(reset);
        clearMcpToken();
        S.notice1Err = false;
        S.notice1 = tr("aio.c4.resetDone");
        S.modelAuthError = null;
        await loadStatus();
        if (typeof CustomEvent === "function") {
          window.dispatchEvent(new CustomEvent("kaskad:ai-updated"));
        }
      },
    });

    return settingsCard("voice", tr("aio.c4.title"), badge,
      mk("div", { class: "w2-card-eq__body" }, [
        mk("div", { class: "w2-kv-list" }, [
          kvRow(tr("aio.c4.tgK"), tgTxt, false),
          kvRow(tr("aio.c4.sttK"), sttTxt, false),
          kvRow(tr("aio.c4.lastVoiceK"), lvTxt, false),
        ]),
        mk("p", { class: "w2-hint", text: tr(vCap.chatgpt_dictation ? "aio.c4.sttLocalInfo" : "aio.c4.sttReview") }),
        mk("div", { class: "w2-field" }, [mk("span", { class: "w2-field__lbl", text: tr("aio.c4.scopeLbl") }), vsSeg]),
        mk("p", { class: "w2-hint", text: tr(VS_DESC_KEY[curVs]) }),
      ]),
      mk("div", { class: "w2-card__foot--2col" }, [btnDock, btnReset])
    );
  }

  function draw() {
    if (!S.host) return;
    const root = mk("div", { class: "w2-aio-root" }, [
      mk("div", { class: "w2-aio-intro" }, [
        mk("h2", { class: "w2-aio-intro__t", text: tr("aio.pageTitle") }),
        mk("p", { class: "w2-aio-intro__s", text: tr(window.innerWidth <= 960 ? "aio.pageBrief" : "aio.pageSub") }),
      ]),
      mk("div", { class: "w2-b1-stack" }, [
        buildOperatorCard(),
        buildMcpCard(),
        buildVoiceCard(),
      ]),
      buildWizardModal(),
    ]);
    // A pending search can finish after Escape has restored focus to the operator card.
    const restore = document.activeElement && document.activeElement === memoryOpener();
    S.host.replaceChildren(root);
    if (memoryDialog) memoryDialog.refresh();
    else if (restore) memoryOpener().focus({ preventScroll: true });
  }

  function build(host) {
    S.host = host;
    draw();
    loadStatus();
  }

  function clearMcpToken() {
    S.issuedTokenOnce = "";
    S.issuedTokenId = "";
    S.clientName = "";
    S.notice2Err = false;
    S.notice2 = "";
    S.mcpStepActive = 1;
  }

  function leave() {
    expandedCards.clear();
    modelRequest += 1;
    S.modelsFetching = false;
    S.modelAuthError = null;
    clearMcpToken();
    stopOAuthPoll();
    S.wizardOpen = false;
    S.oauthOpen = false;
    S.oauthFlow = null;
    S.oauthPasteDraft = "";
    S.oauthBusy = false;
    if (memoryDialog) memoryDialog.close();
    S.host = null;
  }

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && S.wizardOpen) {
        ev.preventDefault();
        closeWizard();
      }
    });
  }

  const def = {
    build,
    mount: build,
    leave,
    reload: loadStatus,
    openWizard,
    closeWizard,
    resolveApiUrl,
    res: [],
  };

  window.KaskadAiOperator = Object.freeze(def);
  const K = window.KaskadPanel;
  if (K && typeof K.part === "function") {
    if (!K.part("ai-operator", def) && typeof K.page === "function") {
      K.page("ai-operator", def);
    }
  }

  window.addEventListener("kaskad:ai-updated", () => {
    if (S.host && S.host.isConnected && !S.wizardOpen) loadStatus();
  });
})();
