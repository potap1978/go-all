/* A human controls a private Chromium workspace. Frames and
   input stay out of the job feed, recording, model and local storage. */
(function (K) {
  "use strict";
  const { el, U, t, toast, openDialog, API } = K;
  const api = API.exitProviders;
  const sites = { adminvps: ["AdminVPS", "my.adminvps.ru"], cloudvps: ["Cloud VPS", "client.cloudvps.by"], aeza: ["Aeza", "my.aeza.net"] };
  const privateMode = () => !!(window.KaskadStream && window.KaskadStream.on);
  const reason = (code) => ({ low_memory: "pb.memory", oom_killed: "pb.oom", blocked: "pb.blocked", busy: "pb.busy",
    browser_missing: "pb.prepareInfo", browser_profile: "pb.profile", browser_start: "pb.startError",
    setup_failed: "pb.setupFailed", setup_space: "pb.space", setup_platform: "pb.platform", setup_busy: "pb.aptBusy",
    net: "pb.network", expired: "pb.expired",
    timeout: "pb.expired", stale: "pb.expired", layout_changed: "pb.changed" })[code] || "pb.error";
  function open(provider, account, refresh, opts = {}, autoPrepare = true) {
    if (!Object.prototype.hasOwnProperty.call(sites, provider) || privateMode()) return;
    const [name, domain] = sites[provider];
    const mobile = K.isPhone() || window.innerWidth < 620;
    const width = mobile ? 420 : 1280, height = mobile ? 670 : 800;
    const ui = window.KaskadPartnerViewer.shell(name, domain, "login", () => {
      closed = true;
      stop();
      if (signed && opts.mode !== "wizard" && !privateMode() && typeof refresh === "function") refresh();
    });
    const { dialog, screen, image } = ui;
    // Native mobile keyboard for the focused remote control. No local form,
    // field names, retained value, key history or document-wide key listeners.
    const input = el("input", { type: "password", class: "pk-keyboard", "aria-label": t("pb.form"), autocomplete: "off",
      autocapitalize: "off", autocorrect: "off", spellcheck: "false", inputmode: "text", enterkeyhint: "go" });
    screen.append(input);
    ui.stage.style.setProperty("--pv-ratio", String(width / height));
    let handle = "", seq = 0, timer, guard, closed = false, busy = false, queued = [], last = 0, idle = 0;
    const strip = el("div", { class: "pt-strip" });
    const tablist = el("div", { class: "pt-list", role: "tablist", "aria-label": t("pt.browser") });
    const plus = ui.ctrl("pt.tab", "+", addTab);
    strip.append(tablist, plus);
    dialog.box.querySelector(".gx-sheet__tt").replaceWith(strip);
    dialog.box.classList.add("pt-workspace");
    const routeNames = { cabinet: "pt.cabinet", services: "pt.services", tickets: "pt.tickets",
      dns_a: "pt.dns", buy_domain: "pt.domains", login: "pt.login" };
    const brand = (id) => id === "iwtsy" ? "iwtsy.com" : sites[id]?.[0];
    const back = ui.ctrl("pt.back", "←", () => navigate(["back"]));
    const forward = ui.ctrl("pt.forward", "→", () => navigate(["forward"]));
    const reload = ui.ctrl("pt.reload", "↻", () => navigate(["reload"]));
    const home = ui.ctrl("pt.home", "⌂", () => navigate(["home"]));
    const lock = ui.domainEl.firstChild;
    const addressField = (cls) => el("input", { class: cls, type: "url", inputmode: "url", enterkeyhint: "go",
      autocomplete: "off", spellcheck: "false", autocapitalize: "off", autocorrect: "off",
      maxlength: "4096", "aria-label": t("pt.address"), placeholder: t("pt.address") });
    const address = addressField("pt-location");
    let origin = "https://" + domain;
    address.value = origin;
    function webURL(value) {
      const text = value.trim();
      if (!text || /[\\\s]/.test(text)) return;
      try {
        const url = new URL(/^[a-z][a-z0-9+.-]*:/i.test(text) ? text : "https://" + text);
        if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password && !url.port &&
            url.href.length <= 4096 && (url.hostname.includes(".") || url.hostname.startsWith("["))) return url.href;
      } catch (_) {}
    }
    function go() {
      const url = webURL(address.value);
      if (!url) {
        address.setAttribute("aria-invalid", "true");
        ui.describe(t("pt.scope"), false);
        address.focus();
        return;
      }
      address.blur();
      navigate(["go", url]);
    }
    address.addEventListener("focus", () => address.select());
    address.addEventListener("input", () => address.removeAttribute("aria-invalid"));
    address.addEventListener("blur", () => { address.value = origin; address.removeAttribute("aria-invalid"); });
    address.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.isComposing) return;
      if (e.key === "Enter") { e.preventDefault(); go(); }
      if (e.key === "Escape") { e.preventDefault(); address.blur(); }
    });
    ui.domainEl.lastChild.replaceWith(address);
    const submit = ui.ctrl("pt.go", "→", go);
    submit.addEventListener("pointerdown", e => e.preventDefault());
    ui.domainEl.append(submit);
    ui.bar.prepend(el("div", { class: "pt-nav" }, back, forward, reload, home));
    let tabKey = "", active = 0, current = provider, nav = null, signed = false;
    const planned = Array.isArray(opts.tabs) ? opts.tabs.slice(0, 5) : [];
    const sections = ["cabinet", "services", "tickets", "dns_a", "buy_domain"];
    function addTab() {
      if (closed || privateMode() || !handle || nav) return;
      const rows = el("div", { class: "pt-picks" });
      const extra = el("div", { class: "pt-picks" });
      const error = el("div", { class: "gx-hint", role: "status" });
      const url = addressField("gx-input");
      const choice = openDialog({ title: t("pt.tab"), ape: false, top: true, size: "sm",
        blocks: [el("div", { class: "pt-address" }, url, U.btn(t("pt.next"), "primary", visit, { md: true })),
          error, U.p(t("pt.dnsHint")), rows, extra] });
      function openTab(cmd) { choice.close(); navigate(cmd); }
      function visit() {
        const link = webURL(url.value);
        if (!link) { error.textContent = t("pt.scope"); return; }
        openTab(["link", link]);
      }
      url.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); visit(); } });
      for (const id of [...Object.keys(sites), "iwtsy"]) {
        rows.append(U.btn(brand(id), "tertiary", () => openTab(["new", id, "cabinet"]), { md: true }));
      }
      if (sites[current]) {
        extra.append(el("strong", { text: brand(current) + " · " + t("pt.sections") }));
        for (const key of sections.slice(1)) extra.append(U.btn(t(routeNames[key]), "tertiary",
          () => openTab(["new", current, key]), { md: true }));
      }
    }
    function navigate(cmd) {
      if (!handle || nav || closed || privateMode()) return;
      nav = cmd;
      queued.length = 0;
      input.value = "";
      ui.describe(t("pt.start"), false);
      schedule(0);
    }
    function renderTabs(result) {
      const tab = result.tabs.find((v) => v.id === result.active);
      if (!tab) return;
      if (active && active !== tab.id) {
        queued.length = 0;
        input.value = "";
        ui.stage.scrollTo(0, 0);
      }
      active = tab.id;
      current = tab.site;
      signed = signed || result.signed.length > 0 || !!result.expired?.length;
      back.disabled = !result.back;
      forward.disabled = !result.forward;
      const host = tab.host.includes(":") ? "[" + tab.host + "]" : tab.host;
      origin = tab.scheme === "about" ? "about:blank" : (tab.scheme || "https") + "://" + host;
      if (document.activeElement !== address) address.value = origin;
      lock.style.display = tab.scheme !== "https" || result.notice === "offline" ? "none" : "";
      const key = JSON.stringify([result.tabs, active]);
      if (key !== tabKey) {
        tabKey = key;
        const items = result.tabs.map((v) => {
          const selected = v.id === active, title = v.site === "web" ? v.host : brand(v.site) + (routeNames[v.section] ? " · " + t(routeNames[v.section]) : "");
          const button = el("button", { type: "button", role: "tab", class: "pt-label", "aria-selected": String(selected), title,
            onclick: () => { if (!selected) navigate(["switch", v.id]); }, text: title });
          const remove = result.tabs.length === 1 ? null : ui.ctrl("pt.close", "×", () => navigate(["drop", v.id]));
          return el("div", { class: "pt-tab" + (selected ? " is-on" : "") }, button, remove);
        });
        tablist.replaceChildren(...items);
        const chosen = tablist.querySelector(".is-on");
        if (chosen) tablist.scrollLeft += chosen.getBoundingClientRect().left - tablist.getBoundingClientRect().left +
          chosen.offsetWidth / 2 - tablist.clientWidth / 2;
      }
      const note = { limit: "pt.limit", blocked: "pt.scope", offline: "pt.offline", memory: "pt.low",
        captcha: "pt.captcha", captcha_wait: "pt.captchaWait", captcha_failed: "pt.captchaFailed" }[result.notice];
      ui.describe(t(note || (result.signed.includes(current) ? "pt.connected" : tab.section === "login" && sites[current] ? "pt.aff" :
        opts.fromAI ? "pt.operator" : "pt.ready")), false);
      if (planned.length && !nav) {
        const row = planned.shift();
        if (row && brand(row.provider) && [...sections, "add_ipv4", "change_ip"].includes(row.section)) {
          navigate(["new", row.provider, row.section]);
        }
      }
    }

    const stop = () => {
      clearTimeout(timer);
      clearInterval(guard);
      queued.length = 0;
      nav = null;
      address.value = "";
      input.value = "";
      image.removeAttribute("src");
      screen.hidden = true;
      window.removeEventListener("pagehide", leave);
      if (handle && !busy) {
        const id = handle;
        handle = "";
        api.browser({ op: "close", window: id }).catch(() => {});
      }
    };
    function leave() { dialog.close(); }
    const cancel = U.btn(t("c.close"), "tertiary", leave, { md: true });
    const next = U.btn(t("pb.tab"), "tertiary", () => { input.focus({ preventScroll: true }); push(["key", "Tab"]); }, { md: true });
    next.disabled = true;
    dialog.setFoot([el("span", { class: "gx-hint pv-help", text: t(opts.mode === "wizard" ? "pb.help" : "pt.help") }), next, cancel]);
    async function prepare(start) {
      if (closed || !dialog.box.isConnected || privateMode()) return;
      ui.describe(t("pb.preparing"), false);
      dialog.setFoot([cancel]);
      let result;
      try { result = await api.browser({ op: start ? "prepare" : "prepare_status" }); }
      catch (e) { result = { code: "net" }; }
      if (closed || !dialog.box.isConnected || privateMode()) return;
      if (result.code === "preparing") { timer = setTimeout(() => prepare(false), 2500); return; }
      if (result.code !== "prepared") { fail(result.code); return; }
      leave();
      // Preserve the requested profile, wizard and tabs. Never loop if the
      // browser went missing again after setup reported success.
      open(provider, account, refresh, opts, false);
    }
    function fail(code) {
      stop();
      ui.reset();
      ui.describe(t(reason(code)), true);
      if (["browser_missing", "setup_failed", "setup_space", "setup_busy"].includes(code)) {
        dialog.setFoot([cancel, U.btn(t("pb.prepare"), "primary", () => prepare(true), { md: true })]);
        return;
      }
      dialog.setFoot([cancel, U.btn(t("pb.retry"), "primary", () => { leave(); open(provider, account, refresh, opts); }, { md: true })]);
    }
    function schedule(delay) {
      clearTimeout(timer);
      if (!busy && !closed) timer = setTimeout(turn, delay);
    }
    async function turn() {
      if (busy || closed) return;
      if (privateMode() || !dialog.box.isConnected) { leave(); return; }
      busy = true;
      const body = handle ? { op: "frame", window: handle, seq, events: nav ? [nav] : queued.splice(0, 12) } :
        { op: "open", provider, account_id: account, device: mobile ? "mobile" : "desktop",
          mode: opts.mode || "login", section: opts.section || "cabinet" };
      const moving = !!nav;
      const visiting = moving && ["link", "go"].includes(nav[0]);
      if (moving) { if (!visiting && nav[0] !== "select_all") ui.reset(); nav = null; }
      let result;
      try { result = await api.browser(body); }
      catch (e) { result = { ok: false, code: e && e.code }; }
      finally { busy = false; if (body.events) body.events.length = 0; }
      if (result.window) { handle = result.window; seq = result.seq; }
      if (closed || !dialog.box.isConnected || privateMode()) { stop(); leave(); return; }
      if (visiting && result.code === "invalid") {
        ui.describe(t("pt.scope"), false);
        schedule(2800);
        return;
      }
      if (result.code === "signed") {
        handle = "";
        leave();
        // The wizard displays sign-in status inline. A toast covers its actions on phones.
        if (opts.mode !== "wizard") toast(t("pb.signed", { name }), "", "success");
        if (typeof refresh === "function") refresh();
        return;
      }
      if (body.op === "open" && !handle && result.code === "browser_missing" && autoPrepare) {
        return prepare(true);
      }
      if (!result.ok || !handle) { fail(result.code); return; }
      if (result.tabs) renderTabs(result);
      if (result.frame) {
        ui.display({ image: result.frame });
        if (!result.tabs) ui.describe(t("pv.signin"), false);
        next.disabled = false;
      }
      const recent = Date.now() - last < 2200;
      idle = recent || result.frame ? 0 : idle + 1;
      schedule(nav || queued.length ? 0 : result.code === "waiting" || moving ? 230 : recent ? 200 : idle > 5 ? 3000 : 740);
    }
    function push(ev) {
      if (closed || !handle || nav && nav[0] !== "select_all" || screen.hidden || privateMode()) return;
      if (queued.length > 160) { leave(); return; }
      last = Date.now();
      if (ev[0] === "move" && queued.length && queued[queued.length - 1][0] === "move") {
        queued[queued.length - 1] = ev;
        return;
      }
      if (ev[0] === "text" && queued.length && queued[queued.length - 1][0] === "text" && queued[queued.length - 1][1].length + ev[1].length < 480) {
        queued[queued.length - 1][1] += ev[1];
      } else queued.push(ev);
      schedule(ev[0] === "move" ? 100 : 35);
    }
    function point(e) {
      const r = image.getBoundingClientRect();
      return [Math.min(width - 1, Math.max(0, Math.floor((e.clientX - r.left) * width / r.width))),
        Math.min(height - 1, Math.max(0, Math.floor((e.clientY - r.top) * height / r.height)))];
    }
    function tap(e) {
      if (!e.isTrusted || !image.complete) return;
      const [x, y] = point(e);
      if (e.metaKey || e.ctrlKey || e.button === 1) {
        e.preventDefault();
        navigate(["open_link", x, y]);
        return;
      }
      input.focus({ preventScroll: true });
      push(["tap", x, y]);
    }
    image.addEventListener("click", tap);
    image.addEventListener("pointermove", (e) => {
      if (e.isTrusted && e.pointerType === "mouse" && !e.buttons && image.complete) push(["move", ...point(e)]);
    });
    image.addEventListener("auxclick", (ev) => { if (ev.button === 1) tap(ev); });
    image.addEventListener("wheel", (e) => {
      if (!e.isTrusted || e.ctrlKey || !e.deltaY) return;
      e.preventDefault();
      push(["wheel", Math.sign(e.deltaY) * Math.min(480, Math.ceil(Math.abs(e.deltaY))), ...point(e)]);
    }, { passive: false });
    let startY;
    image.addEventListener("touchstart", (e) => {
      startY = e.isTrusted && e.touches.length === 1 ? e.touches[0].clientY : undefined;
    }, { passive: true });
    image.addEventListener("touchmove", (e) => {
      if (startY === undefined || !e.isTrusted || e.touches.length !== 1) return;
      const y = e.touches[0].clientY, delta = startY - y;
      if (Math.abs(delta) < 8) return;
      e.preventDefault();
      startY = y;
      push(["wheel", Math.round(Math.max(-500, Math.min(500, delta * height / image.clientHeight))), ...point(e.touches[0])]);
    }, { passive: false });
    input.addEventListener("keydown", (ev) => {
      ev.stopPropagation();
      if (!ev.isTrusted || ev.isComposing) return;
      if (ev.key === "Escape") { leave(); return; }
      if ((ev.ctrlKey || ev.metaKey) && ev.code === "KeyA") { ev.preventDefault(); navigate(["select_all"]); return; }
      if (ev.shiftKey && ev.key === "Tab") return;
      if (["Enter", "Tab", "Backspace", "Delete", "Home", "End", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(ev.key)) {
        ev.preventDefault();
        push(["key", ev.key]);
      }
    });
    input.addEventListener("beforeinput", (ev) => {
      if (!ev.isTrusted || ev.isComposing) return;
      if (ev.inputType === "deleteContentBackward") { ev.preventDefault(); push(["key", "Backspace"]); }
    });
    input.addEventListener("input", (ev) => {
      if (ev.isComposing) return;
      const value = input.value;
      input.value = "";
      if (ev.isTrusted && value.length > 0 && value.length <= 512) push(["text", value]);
    });
    window.addEventListener("pagehide", leave);
    guard = setInterval(() => { if (!dialog.box.isConnected || privateMode()) leave(); }, 500);
    turn();
  }

  function connect(account, refresh) {
    if (privateMode()) return;
    const create = el("a", { class: "hp-link", href: "https://my.aeza.net/settings/apikeys",
      target: "_blank", rel: "noopener noreferrer", referrerpolicy: "no-referrer", text: t("pb.createKey") });
    const key = U.input({ type: "password", ac: "off", max: 1024, aria: t("pb.key") });
    const error = el("p", { class: "gx-hint gx-hint--bad", role: "alert" });
    let closed = false;
    const d = openDialog({ title: t("pb.key"), size: "sm", icon: "key", ape: false, onClose: () => { closed = true; key.value = ""; },
      blocks: [create, U.p(t("pb.keyText", { profile: account })), U.field(t("pb.key"), key), error] });
    const save = U.btn(t("pb.save"), "primary", async () => {
      if (privateMode() || !key.value.trim()) { error.textContent = t("pb.keyError"); return; }
      save.disabled = key.disabled = true;
      error.textContent = "";
      try {
        const task = api.connectKey({ account_id: account, key: key.value.trim() });
        key.value = "";
        await task;
        // The server may have saved the key while the user dismissed the dialog.
        // Never resume the order wizard from an abandoned or hidden session.
        if (closed || !d.box.isConnected || privateMode()) return;
        d.close();
        toast(t("pb.connected"), "", "success");
        if (typeof refresh === "function") refresh();
      } catch (e) {
        key.value = "";
        error.textContent = t(["login_required", "blocked", "invalid"].includes(e.code) ? "pb.keyError" : "pb.error");
        save.disabled = key.disabled = false;
      }
    }, { md: true });
    d.setFoot([U.btn(t("c.cancel"), "tertiary", () => d.close(), { md: true }), save]);
  }
  // The only payment UI in K3. No card input, payment iframe, redirect from
  // the worker, or permission to send an approval when focus returns.
  function billing(provider, account, opts = {}) {
    if (privateMode() || !Object.prototype.hasOwnProperty.call(sites, provider)) return;
    const [name, domain] = sites[provider], admin = provider === "adminvps", aeza = provider === "aeza";
    const wrap = (cls, ...nodes) => el("div", { class: cls }, nodes);
    const note = (text) => el("span", { class: "gx-hint", text });
    const status = el("div", { class: "hp-stack", "aria-live": "polite" });
    const choice = wrap("hp-stack"), action = wrap("hp-billing-action");
    const funding = !!opts.retry, quote = opts.quote;
    let method = "card", info = {}, loading = false, refreshPending = false, guard, away = false, refreshTimer, closed = false;
    const d = openDialog({ title: t("pb.methods"), sub: name + " · " + account, size: "md",
      top: true, icon: "shield-check", ape: false, autoFocus: false, onClose: cleanup });
    d.body.classList.add("hp-billing");
    const amount = (price) => price + " " + quote.currency;
    function safeLink(label, path, main) {
      const href = "https://" + domain + path;
      return el("a", { class: main ? "ga-btn ga-btn--primary hp-pay-link" : "hp-link", href,
        target: "_blank", rel: "noopener noreferrer", referrerpolicy: "no-referrer",
        text: t(label) + " ↗", onclick: (e) => {
          if (privateMode() || closed) { e.preventDefault(); d.close(); return; }
          away = true;
        } });
    }
    function select(key) {
      method = key;
      for (const [i, button] of choice.querySelectorAll("button").entries()) {
        button.setAttribute("aria-pressed", String(i === (method === "sbp" ? 1 : 0)));
      }
      render();
    }
    const available = (k) => Array.isArray(info.offers) && info.offers.includes(k);
    function render() {
      const sbp = method === "sbp";
      const bound = info[method] === "linked";
      const known = info[method] === "none";
      const state = info.recurring === method ? "pb.autoOn" : bound ? "pb.saved" : known ? "pb.none" : "pb.verify";
      const path = aeza ? "/finance" : admin || info.topup ? "/clientarea.php?action=addfunds" : "/clientarea.php";
      const summary = [];
      if (quote && quote.price) summary.push(wrap("hp-bar", note(quote.label), el("strong", { text: amount(quote.price) })));
      if (info.balance !== undefined) {
        summary.push(wrap("hp-bar", note(t("xp.balance")), el("strong", { text: info.balance + " " + info.currency })));
        if (quote && quote.currency === info.currency && Number(quote.price) > Number(info.balance)) {
          // Indicative top-up only. The host applies its own minimums and fees.
          const fraction = Math.max(2, (String(quote.price).split(".")[1] || "").length);
          const delta = (Number(quote.price) - Number(info.balance)).toFixed(fraction);
          summary.push(wrap("hp-bar", note(t("pb.short")), el("strong", { text: amount(delta) })));
        }
      }
      if (loading) summary.push(note(t("pb.reading")));
      else if (!info.ok) summary.push(note(t("pb.unknown")));
      status.replaceChildren(...summary);
      status.hidden = !summary.length;
      const instructions = bound && !funding ? "pb.boundHint" : admin ? (sbp ? "pb.adminSbp" : "pb.adminCard") :
        sbp ? "pb.otherSbp" : "pb.otherCard";
      const primary = admin && bound && !funding ? "pb.manage" :
        admin && !sbp && !funding ? "pb.addCard" :
        admin && sbp ? "pb.topSbp" : admin ? "pb.topCard" : "pb.finance";
      const destination = primary === "pb.manage" ? "/account/paymentmethods" :
        primary === "pb.addCard" ? "/account/paymentmethods/add" : path;
      const nodes = [wrap("hp-bar", el("strong", { text: t(sbp ? "pb.bySbp" : "pb.byCard") }),
        el("span", { class: "hp-dot " + (bound ? "active" : ""), text: t(state) }))];
      if (info.recurring === method) nodes.push(note(t("pb.rule", { amount: info.amount, threshold: info.threshold, currency: info.currency })));
      if (!admin && !available(method)) nodes.push(note(t("pb.atHost")));
      nodes.push(el("div", { text: t(instructions) }));
      if (aeza) nodes.push(note(t("pb.aeBalance")));
      nodes.push(safeLink(primary, destination, true));
      if (primary === "pb.manage") nodes.push(safeLink("pb.single", path));
      else if (admin) nodes.push(wrap("hp-bar",
        safeLink("pb.manage", "/account/paymentmethods"),
        !sbp && !bound && funding ? safeLink("pb.addCard", "/account/paymentmethods/add") :
          safeLink("pb.single", path)));
      action.replaceChildren(...nodes);
    }
    async function read() {
      if (closed || privateMode()) return;
      if (loading) { refreshPending = true; return; }
      loading = true;
      if (recheck) recheck.disabled = true;
      render();
      try {
        const result = await api.billing({ provider, account_id: account });
        info = result && result.ok ? result : {};
      } catch (_) { info = {}; }
      loading = false;
      if (closed || privateMode()) return;
      if (refreshPending) { refreshPending = false; return read(); }
      if (recheck) recheck.disabled = false;
      render();
    }
    function resumeView() {
      if (!away || closed || privateMode() || document.hidden) return;
      away = false;
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(read, 500);
    }
    function cleanup() {
      closed = true;
      clearInterval(guard);
      clearTimeout(refreshTimer);
      window.removeEventListener("focus", resumeView);
      document.removeEventListener("visibilitychange", resumeView);
      window.removeEventListener("pagehide", leave);
    }
    function leave() { d.close(); }
    choice.append(U.seg([{ label: t("pb.card"), on: true, pick: () => select("card") },
      { label: t("pb.sbp"), icon: "qr-code", pick: () => select("sbp") }], { full: true, eq: true, aria: t("pb.methods") }));
    d.body.append(status, choice, action, note(t("pb.bankOnly", { domain })));
    if (funding) d.body.append(note(t("pb.again")));
    const recheck = funding && U.btn(t("pb.recheck"), "primary", () => {
      if (closed || loading || privateMode()) return;
      d.close();
      opts.retry();
    }, { md: true });
    d.setFoot([U.btn(t("pb.sync"), "tertiary", read, { md: true, icon: "arrow-rotate-right" }),
      recheck || U.btn(t("c.close"), "tertiary", leave, { md: true })]);
    window.addEventListener("focus", resumeView);
    window.addEventListener("pagehide", leave);
    document.addEventListener("visibilitychange", resumeView);
    guard = setInterval(() => { if (!d.box.isConnected || privateMode()) leave(); }, 300);
    read();
  }
  window.KaskadPartnerWindow = Object.freeze({ open, connect, billing });
})(window.KaskadPanel);
