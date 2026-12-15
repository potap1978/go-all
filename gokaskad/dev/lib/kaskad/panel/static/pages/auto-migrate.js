/* Wave 2 Stream 2D [q03] — Screen 06: Concept C1 SSH Auto-Migration Wizard + Live Post-Migration DNS A-Record Check.
   Registers K.part("auto-migrate", ...) when KaskadPanel is active and exposes window.KaskadAutoMigrate.
   CSP-clean: zero innerHTML, zero inline style attributes, zero eval, secrets wiped from DOM immediately. */
"use strict";

(() => {
  const K = typeof window !== "undefined" ? window.KaskadPanel : null;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const POLL_MS = 1200;
  const PREFLIGHT_DEBOUNCE_MS = 450;

  function dictValue(key) {
    if (K && typeof K.t === "function") {
      const got = K.t(key);
      if (got && got !== key) return got;
    }
    const lang = (typeof document !== "undefined" && document.documentElement && document.documentElement.lang === "en") ? "en" : "ru";
    const en = ((typeof window !== "undefined" && window.KASKAD_I18N_ADD_EN) || {})["auto-migrate"] || {};
    const ru = ((typeof window !== "undefined" && window.KASKAD_I18N_ADD) || {})["auto-migrate"] || {};
    if (lang === "en" && Object.prototype.hasOwnProperty.call(en, key)) return en[key];
    if (Object.prototype.hasOwnProperty.call(ru, key)) return ru[key];
    return key;
  }

  function tr(key, vars) {
    let s = String(dictValue(key));
    if (vars && typeof vars === "object") {
      Object.keys(vars).forEach((k) => {
        s = s.split("{" + k + "}").join(String(vars[k]));
      });
    }
    return s;
  }

  function dom(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs && typeof attrs === "object") {
      Object.keys(attrs).forEach((k) => {
        const v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") node.className = String(v);
        else if (k === "text") node.textContent = String(v);
        else if (k === "value") node.value = String(v);
        else if (k === "hidden") node.hidden = Boolean(v);
        else if (k === "disabled") node.disabled = Boolean(v);
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
        else node.setAttribute(k, v === true ? "" : String(v));
      });
    }
    const appendChild = (c) => {
      if (c === null || c === undefined || c === false) return;
      if (Array.isArray(c)) c.forEach(appendChild);
      else if (typeof c === "string" || typeof c === "number") node.appendChild(document.createTextNode(String(c)));
      else node.appendChild(c);
    };
    children.forEach(appendChild);
    return node;
  }

  function svgIcon(kind, size) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("width", String(size || 16));
    svg.setAttribute("height", String(size || 16));
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.setAttribute("fill", "currentColor");
    const addPath = (d, evenodd) => {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      if (evenodd) {
        p.setAttribute("fill-rule", "evenodd");
        p.setAttribute("clip-rule", "evenodd");
      }
      svg.appendChild(p);
    };
    if (kind === "server") {
      addPath("M4 3.5h8A1.5 1.5 0 0 1 13.5 5v2.25h-11V5A1.5 1.5 0 0 1 4 3.5M2.5 8.75V11A1.5 1.5 0 0 0 4 12.5h8a1.5 1.5 0 0 0 1.5-1.5V8.75zM1 5a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H4a3 3 0 0 1-3-3zm2.75.5a.75.75 0 0 1 .75-.75H7a.75.75 0 0 1 0 1.5H4.5a.75.75 0 0 1-.75-.75m.75 4.25a.75.75 0 0 0 0 1.5H7a.75.75 0 0 0 0-1.5z", true);
    } else if (kind === "close") {
      addPath("M3.47 3.47a.75.75 0 0 1 1.06 0L8 6.94l3.47-3.47a.75.75 0 1 1 1.06 1.06L9.06 8l3.47 3.47a.75.75 0 1 1-1.06 1.06L8 9.06l-3.47 3.47a.75.75 0 0 1-1.06-1.06L6.94 8L3.47 4.53a.75.75 0 0 1 0-1.06", true);
    } else if (kind === "check") {
      addPath("M13.488 3.43a.75.75 0 0 1 .081 1.058l-6 7a.75.75 0 0 1-1.1.042l-3.5-3.5A.75.75 0 0 1 4.03 6.97l2.928 2.927l5.473-6.385a.75.75 0 0 1 1.057-.081", true);
    } else if (kind === "shield") {
      addPath("m3.003 4.702l4.22-2.025a1.8 1.8 0 0 1 1.554 0l4.22 2.025a.89.89 0 0 1 .503.8V6a8.55 8.55 0 0 1-3.941 7.201l-.986.631a1.06 1.06 0 0 1-1.146 0l-.986-.63A8.55 8.55 0 0 1 2.5 6v-.498c0-.341.196-.652.503-.8m3.57-3.377L2.354 3.35A2.39 2.39 0 0 0 1 5.502V6a10.05 10.05 0 0 0 4.632 8.465l.986.63a2.56 2.56 0 0 0 2.764 0l.986-.63A10.05 10.05 0 0 0 15 6v-.498c0-.918-.526-1.755-1.354-2.152l-4.22-2.025a3.3 3.3 0 0 0-2.852 0M11.1 6.45a.75.75 0 1 0-1.2-.9L7.419 8.858L6.03 7.47a.75.75 0 0 0-1.06 1.06l2 2a.75.75 0 0 0 1.13-.08z", true);
    } else if (kind === "warn") {
      addPath("M8 1.5a6.5 6.5 0 1 0 0 13a6.5 6.5 0 0 0 0-13M0 8a8 8 0 1 1 16 0A8 8 0 0 1 0 8m8-3.5a.75.75 0 0 1 .75.75v3a.75.75 0 0 1-1.5 0v-3A.75.75 0 0 1 8 4.5M8 11a1 1 0 1 0 0 2a1 1 0 0 0 0-2", true);
    }
    const wrap = dom("span", { class: "gi", "aria-hidden": "true" });
    wrap.appendChild(svg);
    return wrap;
  }

  function ensureStylesheet() {
    if (typeof document === "undefined" || !document.head) return;
    if (document.getElementById("kaskad-auto-migrate-css")) return;
    const links = Array.from(document.querySelectorAll('link[rel="stylesheet"]'));
    if (links.some((l) => (l.getAttribute("href") || "").indexOf("auto-migrate.css") >= 0)) return;
    let prefix = "";
    const ref = links.find((l) => (l.getAttribute("href") || "").indexOf("styles.css") >= 0);
    if (ref) {
      const h = ref.getAttribute("href") || "";
      const idx = h.indexOf("styles.css");
      if (idx > 0) prefix = h.slice(0, idx);
    }
    const link = dom("link", { id: "kaskad-auto-migrate-css", rel: "stylesheet", href: prefix + "auto-migrate.css" });
    document.head.appendChild(link);
  }

  function isMockMode() {
    if (typeof location === "undefined" || !location.search) return false;
    try {
      return new URLSearchParams(location.search).get("mock") === "1";
    } catch (_e) {
      return String(location.search).indexOf("mock=1") >= 0;
    }
  }

  function resolveApiUrl(path) {
    if (K && typeof K.apiUrl === "function") return K.apiUrl(path);
    const pathname = (typeof location !== "undefined" && location.pathname) ? location.pathname : "/";
    const base = String(pathname).replace(/[^/]*$/, "") || "/";
    return base + String(path || "").replace(/^\//, "");
  }

  async function apiCall(method, path, body) {
    if (K && typeof K.req === "function") {
      return K.req(method, path, body);
    }
    const headers = { Accept: "application/json" };
    if (method !== "GET") {
      headers["X-Kaskad-Admin"] = "1";
      if (body !== undefined) headers["Content-Type"] = "application/json";
    }
    const res = await fetch(resolveApiUrl(path), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
      cache: "no-store",
    });
    const doc = await res.json().catch(() => ({}));
    if (!res.ok || doc.ok === false) {
      const err = new Error(doc.error || ("HTTP " + res.status));
      err.status = res.status;
      err.data = doc;
      throw err;
    }
    return doc;
  }

  function parseHostInput(raw) {
    const s = String(raw || "").trim();
    if (!s) return { host: "", port: 22 };
    const v6Port = s.match(/^\[([^\]]+)\]:([0-9]{1,5})$/);
    if (v6Port) return { host: v6Port[1], port: Number(v6Port[2]) };
    const v6Only = s.match(/^\[([^\]]+)\]$/);
    if (v6Only) return { host: v6Only[1], port: 22 };
    const colons = (s.match(/:/g) || []).length;
    if (colons === 1) {
      const parts = s.split(":");
      if (/^[0-9]{1,5}$/.test(parts[1])) {
        return { host: parts[0], port: Number(parts[1]) };
      }
    }
    return { host: s, port: 22 };
  }

  function looksLikeSshKey(val) {
    const s = String(val || "").trim();
    return s.indexOf("PRIVATE KEY") >= 0 || s.indexOf("-----BEGIN ") === 0;
  }

  const STATE = {
    open: false,
    hostInput: "",
    authKind: "password", // password | key
    preflightState: "idle", // idle | checking | ok | error
    preflightText: "",
    statusDoc: null,
    logsOpen: false,
    logLines: [],
    logSeq: 0,
    busyStart: false,
    busyCancel: false,
    busyFinalize: false,
    dnsBusy: false,
    dnsResult: null,
    dnsCardOpen: false,
    dnsIpDraft: "",
    localErr: "",
    pollTimer: null,
    preflightTimer: null,
    preflightSeq: 0,
    cardBoxes: new Set(),
    refs: null,
    lastFocus: null,
  };

  function stopTimers() {
    if (STATE.pollTimer) {
      clearTimeout(STATE.pollTimer);
      STATE.pollTimer = null;
    }
    if (STATE.preflightTimer) {
      clearTimeout(STATE.preflightTimer);
      STATE.preflightTimer = null;
    }
  }

  function defaultSteps() {
    return [
      { id: "install", num: 1, state: "pending", title: tr("amig.s1Title"), detail: tr("amig.s1Wait"), badge: tr("amig.bWait") },
      { id: "transfer", num: 2, state: "pending", title: tr("amig.s2Title"), detail: tr("amig.s2Wait"), badge: tr("amig.bWait") },
      { id: "ipcert", num: 3, state: "pending", title: tr("amig.s3Title"), detail: tr("amig.s3Wait"), badge: tr("amig.bWait") },
      { id: "nodes", num: 4, state: "pending", title: tr("amig.s4Title"), detail: tr("amig.s4Wait"), badge: tr("amig.bWait") },
    ];
  }

  function activeJob() {
    return STATE.statusDoc && STATE.statusDoc.job ? STATE.statusDoc.job : null;
  }

  function jobHost(job) {
    if (!job) return "";
    return String(job.host || job.target_host || "").trim();
  }

  function jobPort(job) {
    if (!job) return 22;
    return Number(job.port || job.target_port || 22);
  }

  function isJobRunning() {
    const j = activeJob();
    return Boolean(j && (j.state === "running" || j.state === "cancelling"));
  }

  function isJobCompleted(job) {
    return Boolean(job && (job.state === "completed" || job.state === "awaiting_finalize" || job.state === "done"));
  }

  function isCutoverPending(job) {
    if (!job) return false;
    if (job.state === "awaiting_finalize") return true;
    return Boolean(job.state === "completed" && job.cutover_pending);
  }

  function effectiveDomain() {
    const job = activeJob();
    if (job && job.domain) return String(job.domain);
    if (STATE.statusDoc && STATE.statusDoc.domain) return String(STATE.statusDoc.domain);
    if (K && K.state && K.state.site && K.state.site.domain) return String(K.state.site.domain);
    return "";
  }

  function effectiveTargetIp() {
    const job = activeJob();
    const jh = jobHost(job);
    if (jh) return jh;
    const parsed = parseHostInput(STATE.dnsIpDraft || STATE.hostInput);
    return parsed.host || "";
  }

  function formatDnsResultInfo(doc) {
    if (!doc) return { cls: "w2-mig-dns-res", text: "" };
    const domName = doc.domain || effectiveDomain() || "domain";
    const ip = doc.target_ip || effectiveTargetIp() || "—";
    const recs = Array.isArray(doc.records) && doc.records.length
      ? doc.records.join(", ")
      : (Array.isArray(doc.a) && doc.a.length ? doc.a.join(", ") : "—");

    if (doc.state === "no_domain") {
      return { cls: "w2-mig-dns-res", text: tr("amig.dnsNoDomain") };
    }
    if (doc.cloudflare) {
      return { cls: "w2-mig-dns-res is-warn", text: tr("amig.dnsCfWarn", { records: recs }) };
    }
    if (doc.matched || doc.state === "matched") {
      return { cls: "w2-mig-dns-res is-good", text: tr("amig.dnsMatched", { domain: domName, ip: ip, records: recs }) };
    }
    if (doc.state === "partial") {
      return { cls: "w2-mig-dns-res is-warn", text: tr("amig.dnsPartial", { domain: domName, records: recs }) };
    }
    if (doc.state === "pending") {
      return { cls: "w2-mig-dns-res is-warn", text: tr("amig.dnsPending", { domain: domName, records: recs, ip: ip }) };
    }
    if (doc.state === "resolved") {
      return { cls: "w2-mig-dns-res", text: tr("amig.dnsResolved", { domain: domName, records: recs }) };
    }
    return { cls: "w2-mig-dns-res is-bad", text: tr("amig.dnsEmpty", { domain: domName, ip: ip }) };
  }

  async function runDnsCheck(customTargetIp) {
    if (STATE.dnsBusy) return;
    const rawTarget = customTargetIp !== undefined ? customTargetIp : effectiveTargetIp();
    const parsed = parseHostInput(rawTarget);
    const targetIp = parsed.host || "";
    if (targetIp) STATE.dnsIpDraft = targetIp;
    const domain = effectiveDomain();

    STATE.dnsBusy = true;
    STATE.localErr = "";
    paintModal();
    paintCards();

    const payload = {};
    if (targetIp) payload.target_ip = targetIp;
    if (domain) payload.domain = domain;

    try {
      const dnsEndpoint = "/api/migrate/" + "dns-check";
      const doc = await apiCall("POST", dnsEndpoint, payload);
      STATE.dnsResult = doc;
    } catch (err) {
      if (isMockMode()) {
        let mockDns = null;
        try {
          mockDns = await apiCall("POST", "/api/site/dns", { wait: 0 });
        } catch (_e2) {
          mockDns = null;
        }
        const mockDom = domain || (K && K.state && K.state.site && K.state.site.domain) || "";
        if (!mockDom && !mockDns) {
          STATE.dnsResult = {
            ok: true,
            domain: "",
            target_ip: targetIp,
            a: [],
            aaaa: [],
            records: [],
            matched: false,
            state: "no_domain",
            cloudflare: false,
          };
        } else {
          const recList = (mockDns && Array.isArray(mockDns.a) && mockDns.a.length)
            ? mockDns.a.slice()
            : [targetIp || "198.51.100.42"];
          const isMatch = Boolean(targetIp && recList.indexOf(targetIp) >= 0 && recList.length === 1);
          const isPart = Boolean(targetIp && recList.indexOf(targetIp) >= 0 && recList.length > 1);
          STATE.dnsResult = {
            ok: true,
            domain: mockDom || "vpn.example.com",
            target_ip: targetIp,
            a: recList,
            aaaa: (mockDns && Array.isArray(mockDns.aaaa)) ? mockDns.aaaa.slice() : [],
            records: recList,
            matched: isMatch,
            state: !targetIp ? "resolved" : (isMatch ? "matched" : (isPart ? "partial" : "pending")),
            cloudflare: Boolean(mockDns && mockDns.cloudflare),
          };
        }
      } else {
        STATE.dnsResult = {
          ok: false,
          domain: domain || "—",
          target_ip: targetIp,
          records: [],
          matched: false,
          state: "empty",
        };
        if (err && err.message && STATE.open) {
          STATE.localErr = err.message;
        }
      }
    } finally {
      STATE.dnsBusy = false;
      paintModal();
      paintCards();
    }
  }

  function buildModalDom() {
    if (STATE.refs) return STATE.refs;
    ensureStylesheet();

    const subEl = dom("div", { class: "gx-sheet__sub", text: tr("amig.sub") });
    const closeBtn = dom("button", {
      type: "button",
      class: "gx-close",
      "aria-label": tr("amig.close"),
      onClick: () => handleCloseOrMinimize(),
    }, svgIcon("close", 16));

    const ipInput = dom("input", {
      type: "text",
      id: "mig-ip-input",
      inputmode: "url",
      autocapitalize: "off",
      autocomplete: "off",
      spellcheck: "false",
      placeholder: tr("fmt.amigIpPh"),
      class: "gx-input gx-input--mono",
      onInput: () => {
        STATE.hostInput = ipInput.value;
        STATE.localErr = "";
        schedulePreflight();
      },
    });
    const ipHint = dom("span", { class: "gx-hint", text: tr("amig.ipHintIdle") });

    const authPwBtn = dom("button", {
      type: "button",
      class: "w2-mig-auth-sw__btn is-active",
      text: tr("amig.authPw"),
      onClick: () => {
        STATE.authKind = "password";
        STATE.localErr = "";
        paintModal();
      },
    });
    const authKeyBtn = dom("button", {
      type: "button",
      class: "w2-mig-auth-sw__btn",
      text: tr("amig.authKey"),
      onClick: () => {
        STATE.authKind = "key";
        STATE.localErr = "";
        paintModal();
      },
    });
    const authSwitch = dom("span", { class: "w2-mig-auth-sw" }, authPwBtn, authKeyBtn);

    const pwInput = dom("input", {
      type: "password",
      id: "mig-pw-input",
      autocomplete: "new-password",
      placeholder: tr("amig.pwPh"),
      class: "gx-input gx-input--mono",
      onInput: () => { STATE.localErr = ""; },
    });
    const keyInput = dom("textarea", {
      id: "mig-key-input",
      rows: "2",
      spellcheck: "false",
      placeholder: tr("amig.keyPh"),
      class: "gx-input gx-input--mono w2-ssh-key-in",
      hidden: true,
      onInput: () => { STATE.localErr = ""; },
    });
    const pwHint = dom("span", { class: "gx-hint", text: tr("amig.pwHint") });

    const fieldsGrid = dom("div", { class: "gx-fields__grid gx-fields__grid--2" },
      dom("div", { class: "gx-field" },
        dom("label", { class: "gx-field__l", for: "mig-ip-input", text: tr("amig.ipLabel") }),
        ipInput,
        ipHint,
      ),
      dom("div", { class: "gx-field" },
        dom("div", { class: "w2-mig-field-head" },
          dom("label", { class: "gx-field__l", for: "mig-pw-input" },
            tr("amig.pwLabel"),
            dom("span", { class: "gx-opt", text: tr("amig.pwOpt") }),
          ),
          authSwitch,
        ),
        pwInput,
        keyInput,
        pwHint,
      ),
    );

    const manifestItem = (tKey, dKey) => dom("div", { class: "w2-manifest__item" },
      dom("div", { class: "w2-manifest__t" }, svgIcon("check", 13), dom("span", { text: tr(tKey) })),
      dom("div", { class: "w2-manifest__d", text: tr(dKey) }),
    );

    const manifest = dom("div", { class: "w2-manifest" },
      dom("div", { class: "w2-manifest__h" },
        dom("span", { text: tr("amig.manTitle") }),
        dom("span", { class: "w2-mono-pill w2-mono-pill--ok", text: tr("amig.manPill") }),
      ),
      dom("div", { class: "w2-manifest__grid" },
        manifestItem("amig.m1Title", "amig.m1Desc"),
        manifestItem("amig.m2Title", "amig.m2Desc"),
        manifestItem("amig.m3Title", "amig.m3Desc"),
        manifestItem("amig.m4Title", "amig.m4Desc"),
      ),
    );

    const stepsBox = dom("div", { class: "gx-stat w2-mig-steps", hidden: true });
    const alertBox = dom("div", { class: "gx-al", hidden: true });
    const logLinesBox = dom("div", { class: "w2-ssh-log__box", role: "log", "aria-live": "polite" });
    const logDrawer = dom("div", { class: "w2-ssh-log", id: "mig-ssh-log", hidden: true },
      dom("div", { class: "w2-ssh-log__head" }, dom("span", { text: tr("amig.logTitle") })),
      logLinesBox,
    );

    const footLeft = dom("div", {});
    const footRight = dom("div", { class: "w2-dlg-mig__acts" });
    const foot = dom("div", { class: "gx-dlg__foot" }, footLeft, footRight);

    const dialog = dom("div", {
      class: "gx-dlg w2-dlg-mig",
      id: "migrateDialog",
      role: "dialog",
      tabindex: "-1",
      "aria-modal": "true",
      "aria-labelledby": "mig-title",
    },
      dom("div", { class: "gx-sheet__head" },
        dom("div", { class: "gx-sheet__ic" }, svgIcon("server", 20)),
        dom("div", { class: "gx-sheet__tt" },
          dom("h2", { class: "gx-sheet__title", id: "mig-title", text: tr("amig.title") }),
          subEl,
        ),
        K && K.apeButton ? K.apeButton("migrate") : null,
        closeBtn,
      ),
      dom("div", { class: "gx-dlg__body" }, fieldsGrid, manifest, stepsBox, alertBox, logDrawer),
      foot,
    );

    const backdrop = dom("div", {
      class: "w2-modal-backdrop",
      id: "migrateModalBackdrop",
      role: "presentation",
      hidden: true,
      onClick: (ev) => {
        if (ev.target === backdrop) handleCloseOrMinimize();
      },
    }, dialog);

    document.body.appendChild(backdrop);
    document.addEventListener("keydown", (ev) => {
      if (STATE.open && ev.key === "Escape") {
        ev.preventDefault();
        handleCloseOrMinimize();
      }
    });

    STATE.refs = {
      backdrop,
      dialog,
      subEl,
      ipInput,
      ipHint,
      pwHint,
      authPwBtn,
      authKeyBtn,
      pwInput,
      keyInput,
      stepsBox,
      alertBox,
      logDrawer,
      logLinesBox,
      footLeft,
      footRight,
    };
    return STATE.refs;
  }

  function renderStepRow(step, idx) {
    const defaultList = defaultSteps();
    const fallbackStep = defaultList[idx] || {};
    let markCls = "gx-stat__m";
    let markChild = dom("span", { class: "gx-mono", text: String(step.num || fallbackStep.num || "") });
    let chipCls = "gx-chip w2-badge-96";
    let badgeFallback = tr("amig.bWait");
    if (step.state === "done") {
      markCls += " gx-stat__m--success";
      markChild = svgIcon("check", 13);
      chipCls += " gx-chip--success";
      badgeFallback = tr("amig.bDone");
    } else if (step.state === "running") {
      markCls += " gx-stat__m--accent";
      markChild = dom("span", { class: "gx-spin gx-spin--sm" });
      chipCls += " gx-chip--checking";
      badgeFallback = tr("amig.bRun");
    } else if (step.state === "failed") {
      markCls += " gx-stat__m--danger";
      markChild = svgIcon("warn", 13);
      chipCls += " gx-chip--danger";
      badgeFallback = tr("amig.bFail");
    } else if (step.state === "rolled_back") {
      markCls += " gx-stat__m--warning";
      markChild = svgIcon("warn", 13);
      chipCls += " gx-chip--warning";
      badgeFallback = tr("amig.bRolledBack");
    }
    return dom("div", { class: "gx-stat__row" },
      dom("div", { class: markCls }, markChild),
      dom("div", { class: "gx-stat__b" },
        dom("div", { class: "gx-stat__t", text: step.title || fallbackStep.title || "" }),
        dom("div", { class: "gx-stat__s", text: step.detail || fallbackStep.detail || "" }),
      ),
      dom("div", { class: "gx-stat__side" },
        dom("span", { class: chipCls, "data-col-badge": "06-steps", text: step.badge || badgeFallback }),
      ),
    );
  }

  function paintModal() {
    if (!STATE.refs) return;
    const R = STATE.refs;
    const job = activeJob();
    const running = isJobRunning();
    const completed = isJobCompleted(job);
    const hasStartedStage = Boolean(STATE.busyStart || job);
    const nodesTotal = Number((job && job.nodes_total) || (STATE.statusDoc && STATE.statusDoc.nodes_total) || 0);

    R.subEl.textContent = nodesTotal > 0 ? tr("amig.subNodes", { n: nodesTotal }) : tr("amig.sub");
    const pending = isCutoverPending(job);
    R.ipInput.disabled = running || STATE.busyStart || pending;
    R.pwHint.textContent = tr(pending ? "amig.reauth" : "amig.pwHint");
    R.pwInput.disabled = running || STATE.busyStart;
    R.keyInput.disabled = running || STATE.busyStart;
    R.authPwBtn.disabled = running || STATE.busyStart;
    R.authKeyBtn.disabled = running || STATE.busyStart;

    const useKey = STATE.authKind === "key";
    R.authPwBtn.classList.toggle("is-active", !useKey);
    R.authKeyBtn.classList.toggle("is-active", useKey);
    R.pwInput.hidden = useKey;
    R.keyInput.hidden = !useKey;

    const jHost = jobHost(job);
    const jPort = jobPort(job);
    if (jHost && (pending || !STATE.hostInput)) {
      STATE.hostInput = jPort && jPort !== 22 ? (jHost + ":" + jPort) : jHost;
      R.ipInput.value = STATE.hostInput;
    }

    R.ipInput.classList.toggle("is-good", STATE.preflightState === "ok" || completed);
    R.ipInput.classList.toggle("is-bad", STATE.preflightState === "error");
    R.ipHint.classList.toggle("is-good", STATE.preflightState === "ok");
    R.ipHint.classList.toggle("is-bad", STATE.preflightState === "error");
    if (STATE.preflightState === "checking") {
      R.ipHint.textContent = tr("amig.ipHintChecking");
    } else if (STATE.preflightText) {
      R.ipHint.textContent = STATE.preflightText;
    } else {
      R.ipHint.textContent = tr("amig.ipHintIdle");
    }

    // Concept C1: reveal the 4 live migration stages once migration starts
    R.stepsBox.hidden = !hasStartedStage;
    const steps = (job && Array.isArray(job.steps) && job.steps.length) ? job.steps : defaultSteps();
    R.stepsBox.replaceChildren(...steps.map(renderStepRow));

    // Alert banner (Step 4 completion + Live DNS A-record check, or error/rollback banner)
    const domain = effectiveDomain();
    const targetIp = jHost || parseHostInput(STATE.hostInput).host;
    if (STATE.localErr) {
      R.alertBox.hidden = false;
      R.alertBox.className = "gx-al gx-al--danger";
      R.alertBox.replaceChildren(
        dom("div", { class: "gx-al__icon" }, svgIcon("warn", 14)),
        dom("div", { class: "gx-al__body" }, dom("div", { class: "gx-al__text", text: STATE.localErr })),
      );
    } else if (job && (job.state === "failed" || job.state === "rolled_back" || job.cleanup_warning)) {
      R.alertBox.hidden = false;
      R.alertBox.className = "gx-al " + (job.state === "rolled_back" ? "gx-al--warning" : "gx-al--danger");
      R.alertBox.replaceChildren(
        dom("div", { class: "gx-al__icon" }, svgIcon("warn", 14)),
        dom("div", { class: "gx-al__body" }, dom("div", { class: "gx-al__text", text: job.alert || job.error || "" })),
      );
    } else if (job && (completed || job.stage === "nodes") && targetIp) {
      R.alertBox.hidden = false;
      R.alertBox.className = "gx-al gx-al--success";
      const leadDom = domain || "domain";
      const bodyNodes = (domain || isCutoverPending(job) || !job.alert)
        ? [dom("b", { text: tr("amig.dnsLead", { domain: leadDom, ip: targetIp }) }), tr("amig.dnsTail")]
        : [job.alert || ""];

      const dnsBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-36",
        disabled: STATE.dnsBusy,
        text: tr(STATE.dnsBusy ? "amig.dnsChecking" : "amig.dnsCheckBtn"),
        onClick: () => runDnsCheck(targetIp),
      });
      const alertChildren = [
        dom("div", { class: "gx-al__text" }, ...bodyNodes),
        dom("div", { class: "w2-mig-alert-acts" }, dnsBtn),
      ];
      if (STATE.dnsResult) {
        const fmt = formatDnsResultInfo(STATE.dnsResult);
        alertChildren.push(dom("div", { class: fmt.cls, text: fmt.text }));
      }
      R.alertBox.replaceChildren(
        dom("div", { class: "gx-al__icon" }, svgIcon("shield", 14)),
        dom("div", { class: "gx-al__body" }, ...alertChildren),
      );
    } else {
      R.alertBox.hidden = true;
      R.alertBox.replaceChildren();
    }

    // SSH Log drawer
    R.logDrawer.hidden = !STATE.logsOpen;
    if (STATE.logsOpen) {
      if (!STATE.logLines.length) {
        R.logLinesBox.replaceChildren(dom("div", { class: "w2-ssh-log__line", text: tr("amig.logEmpty") }));
      } else {
        R.logLinesBox.replaceChildren(...STATE.logLines.map((item) => {
          if (typeof item === "string") {
            return dom("div", { class: "w2-ssh-log__line", text: item });
          }
          const cls = "w2-ssh-log__line" + (item.level === "error" ? " is-error" : (item.level === "warn" ? " is-warn" : ""));
          return dom("div", { class: cls, text: "[" + (item.stage || "ssh") + "] " + (item.text || "") });
        }));
        R.logLinesBox.scrollTop = R.logLinesBox.scrollHeight;
      }
    }

    // Footer buttons
    const logBtn = dom("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-156",
      "aria-expanded": STATE.logsOpen ? "true" : "false",
      "aria-controls": "mig-ssh-log",
      text: tr(STATE.logsOpen ? "amig.btnHideLog" : "amig.btnOpenLog"),
      onClick: () => toggleLogs(),
    });

    if (running) {
      const stopBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--danger-soft w2-btn-min176",
        disabled: STATE.busyCancel || job.state === "cancelling",
        text: tr(STATE.busyCancel || job.state === "cancelling" ? "amig.btnStopping" : "amig.btnStopRollback"),
        onClick: () => cancelMigration(),
      });
      const minBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--primary w2-btn-156",
        text: tr("amig.btnMinimize"),
        onClick: () => closeModal(),
      });
      R.footLeft.replaceChildren(stopBtn);
      R.footRight.replaceChildren(logBtn, minBtn);
    } else if (job && (completed || job.state === "failed" || job.state === "rolled_back")) {
      const resetBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-min176",
        disabled: STATE.busyFinalize,
        text: tr("amig.btnAgain"),
        onClick: () => resetForNewRun(),
      });
      const pendingCutover = isCutoverPending(job);
      const doneBtn = dom("button", {
        type: "button",
        class: pendingCutover ? "ga-btn ga-btn--tertiary w2-btn-36" : "ga-btn ga-btn--primary w2-btn-156",
        disabled: STATE.busyFinalize,
        text: tr("amig.btnDone"),
        onClick: () => closeModal(),
      });
      R.footLeft.replaceChildren(...(pendingCutover ? [] : [resetBtn]));
      if (pendingCutover) {
        const finBtn = dom("button", {
          type: "button",
          class: "ga-btn ga-btn--primary w2-btn-36",
          disabled: STATE.busyFinalize,
          text: tr(STATE.busyFinalize ? "amig.btnFinalizing" : "amig.btnFinalize"),
          onClick: () => finalizeCutover(),
        });
        R.footRight.replaceChildren(logBtn, finBtn, doneBtn);
      } else {
        R.footRight.replaceChildren(logBtn, doneBtn);
      }
    } else {
      const cancelBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-min176",
        disabled: STATE.busyStart,
        text: tr("amig.btnCancel"),
        onClick: () => closeModal(),
      });
      const checkBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-156",
        disabled: STATE.busyStart || STATE.preflightState === "checking",
        text: tr("amig.btnCheck"),
        onClick: () => runPreflight(true),
      });
      const startBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--primary w2-btn-156",
        disabled: STATE.busyStart,
        text: tr("amig.btnStart"),
        onClick: () => startMigration(),
      });
      R.footLeft.replaceChildren(cancelBtn);
      R.footRight.replaceChildren(checkBtn, startBtn);
    }
  }

  function paintCards() {
    for (const box of Array.from(STATE.cardBoxes)) {
      if (!box.isConnected && box._amigPainted) {
        STATE.cardBoxes.delete(box);
        continue;
      }
      const running = isJobRunning();
      const job = activeJob();
      const jHost = jobHost(job);
      const wrapKids = [];

      const dnsToggleBtn = dom("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-36",
        disabled: STATE.dnsBusy,
        text: tr(STATE.dnsBusy ? "amig.dnsChecking" : "amig.dnsCheckBtn"),
        onClick: () => {
          STATE.dnsCardOpen = true;
          const knownIp = effectiveTargetIp();
          if (knownIp) {
            runDnsCheck(knownIp);
          } else {
            paintCards();
          }
        },
      });

      if (running && job) {
        wrapKids.push(dom("div", { class: "w2-mig-bgbar" },
          dom("span", { text: tr("amig.bgRunning", { host: jHost }) }),
          dom("div", { class: "w2-mig-card-acts" },
            dom("button", {
              type: "button",
              class: "ga-btn ga-btn--primary w2-btn-36",
              text: tr("amig.resumeBtn"),
              onClick: () => openModal(),
            }),
            dnsToggleBtn,
          ),
        ));
      } else {
        wrapKids.push(dom("div", { class: "w2-mig-card-acts" },
          dom("button", {
            type: "button",
            class: "ga-btn ga-btn--primary w2-btn-36",
            text: tr("amig.openBtn"),
            onClick: () => openModal(),
          }),
          dnsToggleBtn,
        ));
      }

      if (STATE.dnsCardOpen || STATE.dnsResult) {
        const ipIn = dom("input", {
          type: "text",
          class: "gx-input gx-input--mono",
          inputmode: "url",
          placeholder: tr("amig.dnsIpPh"),
          value: STATE.dnsIpDraft || effectiveTargetIp(),
          onInput: (ev) => {
            STATE.dnsIpDraft = ev.target.value;
          },
          onKeydown: (ev) => {
            if (ev.key === "Enter") {
              ev.preventDefault();
              runDnsCheck(ipIn.value);
            }
          },
        });
        const runBtn = dom("button", {
          type: "button",
          class: "ga-btn ga-btn--primary w2-btn-36",
          disabled: STATE.dnsBusy,
          text: tr(STATE.dnsBusy ? "amig.dnsChecking" : "amig.dnsRunNow"),
          onClick: () => runDnsCheck(ipIn.value),
        });
        const dnsKids = [
          dom("div", { class: "w2-mig-dns-head" }, dom("span", { text: tr("amig.dnsCardTitle") })),
          dom("div", { class: "w2-mig-dns-row" }, ipIn, runBtn),
        ];
        if (STATE.dnsResult) {
          const fmt = formatDnsResultInfo(STATE.dnsResult);
          dnsKids.push(dom("div", { class: fmt.cls, text: fmt.text }));
        }
        wrapKids.push(dom("div", { class: "w2-mig-dns-box" }, ...dnsKids));
      }

      box.replaceChildren(dom("div", { class: "w2-mig-card-wrap" }, ...wrapKids));
      box._amigPainted = true;
    }
  }

  function schedulePreflight() {
    if (STATE.preflightTimer) {
      clearTimeout(STATE.preflightTimer);
      STATE.preflightTimer = null;
    }
    const parsed = parseHostInput(STATE.hostInput);
    if (!parsed.host) {
      STATE.preflightState = "idle";
      STATE.preflightText = "";
      paintModal();
      return;
    }
    STATE.preflightTimer = setTimeout(() => {
      STATE.preflightTimer = null;
      runPreflight(false);
    }, PREFLIGHT_DEBOUNCE_MS);
  }

  function readAuthPayload(R) {
    if (!R) return { secret: "", isKey: false };
    if (STATE.authKind === "key") {
      const k = String(R.keyInput.value || "").trim();
      return { secret: k, isKey: true };
    }
    const p = String(R.pwInput.value || "");
    if (looksLikeSshKey(p)) {
      return { secret: p.trim(), isKey: true };
    }
    return { secret: p, isKey: false };
  }

  async function runPreflight(withSecret) {
    const parsed = parseHostInput(STATE.hostInput);
    if (!parsed.host) {
      STATE.localErr = tr("amig.errNeedIp");
      paintModal();
      return;
    }
    const seq = ++STATE.preflightSeq;
    STATE.preflightState = "checking";
    STATE.localErr = "";
    paintModal();
    const body = { host: parsed.host, port: parsed.port };
    if (withSecret && STATE.refs) {
      const cred = readAuthPayload(STATE.refs);
      if (cred.secret) {
        if (cred.isKey) body.ssh_key = cred.secret;
        else body.password = cred.secret;
      }
    }
    try {
      const res = await apiCall("POST", "/api/backup/ssh-migrate/preflight", body);
      delete body.password;
      delete body.ssh_key;
      if (seq !== STATE.preflightSeq) return;
      STATE.preflightState = "ok";
      STATE.preflightText = res.hint || res.summary || "";
    } catch (err) {
      delete body.password;
      delete body.ssh_key;
      if (seq !== STATE.preflightSeq) return;
      STATE.preflightState = "error";
      STATE.preflightText = (err && err.message) || "";
    }
    paintModal();
  }

  async function startMigration() {
    if (STATE.busyStart || isJobRunning()) return;
    const R = buildModalDom();
    const parsed = parseHostInput(R.ipInput.value);
    const cred = readAuthPayload(R);
    let secretVal = cred.secret;
    if (!parsed.host) {
      STATE.localErr = tr("amig.errNeedIp");
      paintModal();
      R.ipInput.focus();
      return;
    }
    if (!secretVal) {
      STATE.localErr = tr("amig.errNeedPw");
      paintModal();
      if (STATE.authKind === "key") R.keyInput.focus();
      else R.pwInput.focus();
      return;
    }
    STATE.busyStart = true;
    STATE.localErr = "";
    STATE.dnsResult = null;
    STATE.dnsIpDraft = parsed.host;
    STATE.logLines = [];
    STATE.logSeq = 0;
    // Wipe one-time password / SSH private key from DOM inputs immediately on submit.
    R.pwInput.value = "";
    R.keyInput.value = "";
    paintModal();
    const reqBody = {
      host: parsed.host,
      port: parsed.port,
      include_metrics: true,
      include_ai_memory: true,
    };
    if (cred.isKey) reqBody.ssh_key = secretVal;
    else reqBody.password = secretVal;
    try {
      const doc = await apiCall("POST", "/api/backup/ssh-migrate/start", reqBody);
      secretVal = "";
      delete reqBody.password;
      delete reqBody.ssh_key;
      STATE.statusDoc = doc;
      STATE.busyStart = false;
      paintModal();
      paintCards();
      if (STATE.open && isJobRunning()) {
        ensurePolling();
      } else if (STATE.open && isJobCompleted(activeJob())) {
        fetchLogs().then(() => paintModal());
      }
    } catch (err) {
      secretVal = "";
      delete reqBody.password;
      delete reqBody.ssh_key;
      STATE.busyStart = false;
      STATE.localErr = (err && err.message) || "Failed to start migration";
      paintModal();
    }
  }

  async function finalizeCutover() {
    const job = activeJob();
    if (STATE.busyFinalize || !isCutoverPending(job)) return;
    const cred = readAuthPayload(STATE.refs);
    if (!cred.secret) {
      STATE.localErr = tr("amig.reauth");
      paintModal();
      return;
    }
    const body = { [cred.isKey ? "ssh_key" : "password"]: cred.secret };
    STATE.refs.pwInput.value = "";
    STATE.refs.keyInput.value = "";
    cred.secret = "";
    STATE.busyFinalize = true;
    STATE.localErr = "";
    paintModal();
    try {
      const doc = await apiCall("POST", "/api/backup/ssh-migrate/finalize", body);
      STATE.statusDoc = doc;
      await fetchLogs();
    } catch (err) {
      STATE.localErr = (err && err.message) || "Failed to finalize cutover";
    } finally {
      delete body.password;
      delete body.ssh_key;
      STATE.busyFinalize = false;
      paintModal();
      paintCards();
    }
  }

  async function cancelMigration() {
    if (STATE.busyCancel || !isJobRunning()) return;
    STATE.busyCancel = true;
    paintModal();
    try {
      const doc = await apiCall("POST", "/api/backup/ssh-migrate/cancel", { wait_s: 15 });
      STATE.statusDoc = doc;
      await fetchLogs();
    } catch (err) {
      STATE.localErr = (err && err.message) || "";
    } finally {
      STATE.busyCancel = false;
      paintModal();
      paintCards();
    }
  }

  async function fetchLogs() {
    try {
      const res = await apiCall("GET", "/api/backup/ssh-migrate/logs?since=" + STATE.logSeq);
      if (res && Array.isArray(res.lines) && res.lines.length) {
        STATE.logLines = STATE.logLines.concat(res.lines).slice(-500);
        STATE.logSeq = Number(res.next_seq || STATE.logSeq);
      }
    } catch (_e) {
      /* transient poll failure */
    }
  }

  function toggleLogs() {
    STATE.logsOpen = !STATE.logsOpen;
    paintModal();
    if (STATE.logsOpen) {
      fetchLogs().then(() => paintModal());
    }
  }

  function resetForNewRun() {
    STATE.statusDoc = STATE.statusDoc ? Object.assign({}, STATE.statusDoc, { active: false, state: "idle", job: null }) : null;
    STATE.localErr = "";
    STATE.dnsResult = null;
    STATE.logLines = [];
    STATE.logSeq = 0;
    paintModal();
    paintCards();
  }

  async function pollOnce() {
    try {
      const doc = await apiCall("GET", "/api/backup/ssh-migrate/status");
      STATE.statusDoc = doc;
      if (STATE.logsOpen || isJobRunning()) {
        await fetchLogs();
      }
      paintModal();
      paintCards();
    } catch (_e) {
      /* keep polling only while modal is open and job is running */
    }
    if (STATE.pollTimer) {
      clearTimeout(STATE.pollTimer);
      STATE.pollTimer = null;
    }
    if (STATE.open && isJobRunning()) {
      STATE.pollTimer = setTimeout(pollOnce, POLL_MS);
    }
  }

  function ensurePolling() {
    if (!STATE.open || STATE.pollTimer) return;
    STATE.pollTimer = setTimeout(pollOnce, POLL_MS);
  }

  function openModal(opts) {
    const R = buildModalDom();
    STATE.lastFocus = document.activeElement;
    if (opts && typeof opts.host === "string" && opts.host && !isJobRunning()) {
      STATE.hostInput = opts.host;
      R.ipInput.value = opts.host;
    }
    STATE.open = true;
    R.backdrop.hidden = false;
    const appRoot = document.getElementById("app");
    if (appRoot) appRoot.setAttribute("aria-hidden", "true");
    paintModal();
    pollOnce();
    setTimeout(() => {
      if (!STATE.open) return;
      if (!R.ipInput.disabled && !R.ipInput.value) R.ipInput.focus();
      else R.dialog.focus();
    }, 20);
  }

  function closeModal() {
    stopTimers();
    if (!STATE.refs) {
      STATE.open = false;
      return;
    }
    STATE.open = false;
    STATE.refs.backdrop.hidden = true;
    STATE.refs.pwInput.value = "";
    STATE.refs.keyInput.value = "";
    const appRoot = document.getElementById("app");
    if (appRoot) appRoot.removeAttribute("aria-hidden");
    paintCards();
    if (STATE.lastFocus && typeof STATE.lastFocus.focus === "function") {
      try { STATE.lastFocus.focus(); } catch (_e) { /* detached */ }
    }
  }

  function handleCloseOrMinimize() {
    closeModal();
  }

  const API_EXPORT = {
    build(box) {
      ensureStylesheet();
      STATE.cardBoxes.add(box);
      paintCards();
      pollOnce();
    },
    open(opts) {
      openModal(opts);
    },
    close() {
      closeModal();
    },
    checkDns(targetIp) {
      return runDnsCheck(targetIp);
    },
    status() {
      return STATE.statusDoc;
    },
  };

  if (typeof window !== "undefined") {
    window.KaskadAutoMigrate = API_EXPORT;
  }
  if (K && typeof K.part === "function") {
    K.part("auto-migrate", API_EXPORT);
  }
})();
