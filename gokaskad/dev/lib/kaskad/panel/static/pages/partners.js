/* Partner hosting, order progress and private browser observation. */
(function (K) {
  "use strict";
  const { el, t, U, icon, openDialog, confirmDialog, API, fmtInt, lang, toast } = K;
  const api = API.exitProviders;
  const actions = {
    session_check: "xp.session", services: "xp.services", balance: "xp.balance", invoices: "xp.invoices",
    add_ipv4: "hp.addIp", dns_a: "hp.dns",
    order: "xp.order", change_ip: "xp.change", delete: "xp.delete", promo: "hp.promo",
  };
  const states = {
    queued: "xp.queued", running: "xp.running", blocked: "xp.blocked", awaiting: "xp.awaiting", approved: "xp.approved",
    expired: "xp.expired", cancelled: "xp.cancelled", done: "xp.done", review: "xp.review", failed: "xp.failed", provisioning: "xp.provisioning",
  };
  const codes = {
    login_required: "xp.login", captcha_required: "xp.captcha", unavailable: "xp.off", busy: "xp.busy",
    timeout: "xp.timeout", layout_changed: "xp.layout", adapter_required: "xp.noWrite", quote_required: "xp.quote",
    ipv4_added: "hp.ipDone", dns_updated: "hp.dnsDone",
    ordered: "hp.ordered", disabled: "hp.apiDisabled", not_available: "hp.noOption",
    quote_changed: "xp.changed", payment_required: "xp.payment", unverified: "xp.unknown", blocked: "xp.blocked",
  };
  Object.assign(codes, { unsupported: "hp.limited", applied: "hp.applied", already_applied: "hp.already",
    other_code: "hp.other", rejected: "hp.rejected", no_cart: "hp.noCart", unconfirmed: "hp.uncertain" });
  const steps = { queued: "hp.queued", started: "hp.started", session: "hp.profile", request: "hp.request", redirect: "hp.redirect",
    inspect: "hp.inspect", render: "hp.render", result: "hp.result", cart: "hp.cart", typing: "hp.typing", frame: "hp.move",
    validate: "hp.validate", decision: "hp.decision", quote: "hp.quote" };
  const views = { login: "hp.login", dashboard: "hp.dashboard", services: "xp.services", invoices: "xp.invoices", captcha: "hp.captcha" };
  const sessions = { unknown: "hp.unchecked", active: "hp.active", expired: "hp.expired", captcha: "hp.captcha", checking: "hp.checking", error: "hp.error" };
  const terms = { p1: "hp.month", p2: "hp.three", p3: "hp.six", p4: "hp.year" };
  const periods = { hour: "hp.hour", half_day: "hp.halfDay", day: "hp.day", week: "hp.week",
    month: "hp.oneMonth", quarter_year: "hp.quarter", half_year: "hp.halfYear", year: "hp.oneYear", eternal: "hp.eternal" };
  const aezaOrder = (j) => j.provider === "aeza" && j.action === "order";
  const websiteTasks = { cabinet: "hp.webCabinet", tickets: "hp.inbox", add_ipv4: "hp.addIp", change_ip: "hp.replaceIp",
    dns_a: "hp.dns", buy_domain: "hp.buyDomain" };
  const option = (j) => j.provider === "aeza" && ["add_ipv4", "dns_a"].includes(j.action);
  const warning = (j) => t(j.action === "dns_a" ? "hp.dnsWarn" : j.action === "add_ipv4" ? "hp.ipWarn" : "hp.paymentNotice")
    + (aezaOrder(j) && j.term === "hour" ? " " + t("hp.hourWarn") : "");
  // Partner favicons bundled locally, including the public aeza.net mark.
  const brands = { adminvps: "host-adminvps.png", cloudvps: "host-cloudvps.png", aeza: "host-aeza.png" };
  const div = (cls, ...children) => el("div", { class: cls }, children);
  const label = (text, cls) => el("span", { text, class: cls || "" });
  const note = (text) => label(text, "gx-hint");
  const btn = (key, fn, kind, ic) => U.btn(t(key), kind || "tertiary", fn, { md: true, icon: ic });
  const textBtn = (key, fn) => el("button", { type: "button", class: "hp-link", text: t(key), onclick: fn });
  const check = (key, enabled, fn) => el("label", { class: "hp-toggle" },
    el("input", { type: "checkbox", checked: enabled, onchange: fn }), t(key));
  const when = (s) => new Date(s * 1000).toLocaleString(lang, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const pending = (j) => j && ["running", "queued", "provisioning", "approved"].includes(j.state);
  const streaming = () => !!(window.KaskadStream && window.KaskadStream.on);
  const coupon = (code) => el("span", { class: "hp-coupon" }, code, U.copyIcon(code, { aria: t("c.copy") + " " + code }));
  function registration(p) {
    return el("a", { class: "hp-link hp-reg", href: p.url, target: "_blank", rel: "noopener noreferrer sponsored",
      referrerpolicy: "no-referrer", text: t("hp.reg") });
  }
  const displayName = (j) => ({ adminvps: "AdminVPS", cloudvps: "Cloud VPS", aeza: "Aeza" })[j.provider] || j.provider;
  function describe(j) {
    const r = j.result || {}, bits = [t(j.provider === "aeza" && j.action === "session_check" ? "hp.checkKey" : actions[j.action]), displayName(j)];
    if (!streaming()) {
      if (j.account_id !== "default") bits.push(j.account_id);
      if ((aezaOrder(j) || option(j)) && j.label) bits.push(j.label);
      if (aezaOrder(j) && periods[j.term]) bits.push(t(periods[j.term]));
      if (option(j) && !j.label) bits.push(...[j.target, j.domain, j.ipv4].filter(Boolean));
      if (!option(j) && j.target) bits.push(j.target + (j.action === "promo" ? "" : " × " + j.count));
      if (j.price && !option(j)) {
        const amount = j.price + " " + j.currency;
        bits.push(aezaOrder(j) ? t("hp.approx", { amount }) : amount);
      }
      if (r.balance !== undefined) bits.push(r.balance + " " + r.currency);
      if (r.services_count !== undefined) bits.push(fmtInt(r.services_count));
      if (r.invoices_count !== undefined) bits.push(t("xp.unpaid", { total: r.invoices_count, n: r.unpaid_count }));
    }
    return bits.join(" · ");
  }
  let stop;
  function leave() { if (stop) stop(); stop = null; }
  function build(root) {
    leave();
    let alive = true, data, cardsKey, logKey, detailKey, chosen = "", follow = true;
    let pollTimer, watchTimer, busy = false, version = 0, fetching = false;
    const issue = el("div", { class: "gx-hint gx-hint--bad hp-error", role: "alert" });
    const cards = div("hp-cards"), log = div("hp-log"), detail = div("hp-detail");
    const watch = div("hp-watch"), latest = textBtn("hp.follow", () => { follow = true; render(); });
    const monitor = div("hp-monitor", el("h3", { text: t("hp.watch") }), watch, detail);
    const results = div("hp-log");
    const archive = el("details", {class:"hp-help hp-archive", ontoggle:loadResults},
      el("summary", {text:t("hp.results")}), results);
    const history = div("hp-history", div("hp-bar", el("h3", { text: t("hp.log") }), latest), archive, log);
    const banner = div("hp-bar hp-hero", div("hp-stack", el("h2", { text: t("xp.title") }), note(t("hp.intro"))),
      el("span", { class: "hp-safe" }, icon("shield", 16), t("xp.sub")));
    const pilotBox = div("hp-pilot"), trials = div("hp-stack");
    trials.hidden = true;
    let trialKey = "";
    let pilotKey = "", pilotLoading = false, pilotLive = false;
    const activity = div("hp-bottom", monitor, history);
    activity.hidden = true;
    let preferredPartner;
    const choices = new Map();
    function remember(p, accountId) {
      preferredPartner = p.id;
      if (accountId && choices.get(p.id) !== accountId) {
        choices.set(p.id, accountId);
        if (data) renderCards();
      }
    }
    function addExit(provider = preferredPartner) {
      if (streaming()) return toast(t("hp.stream"));
      if (!provider) return K.openNodeAdd({});
      const profile = choices.get(provider) || "default";
      const partner = data?.partners.find(p => p.id === provider);
      if (!partner) return;
      const connected = row => row.account_id === profile && row.status === "active";
      if (webProfiles(partner).some(connected) || (provider === "aeza" && profiles(partner).some(connected)))
        return K.openNodeAdd({ provider, profile });
      // The wizard opens the partner referral in the login tab. Only its
      // verified sign-in callback can continue. Closing the tab cancels here.
      K.openPartnerLogin(provider, profile, () => {
        if (!alive || !root.isConnected || streaming()) return;
        refresh();
        K.openNodeAdd({ provider, profile });
      }, { mode:"wizard" });
    }
    const shortcuts = div("hp-bar hp-shortcuts",
      btn("hp.addExit", () => addExit(), "primary", "server"),
      btn("hp.addVps", () => K.openNodeAdd({ existing: true }), "tertiary", "plus"),
      btn("hp.askAi", () => {
        if (streaming()) return toast(t("hp.stream"));
        if (window.KaskadAiPopup?.open) window.KaskadAiPopup.open();
        else toast(t("hp.aiUnavailable"));
      }));
    root.append(banner, shortcuts, issue, pilotBox, trials, cards, activity, div("hp-policy", icon("lock", 14), t("xp.policy")));
    const visible = () => alive && root.isConnected && !document.hidden;
    const profiles = (p) => data.sessions.filter((s) => s.provider === p.id);
    const cap = (p) => data.browser.capabilities[p.id] || { actions: [] };
    const find = (id) => data.jobs.find((j) => j.job_id === id);
    const report = () => { issue.textContent = t(data ? "hp.reconnecting" : "hp.retrying"); };
    const webProfiles = (p) => p.id === "aeza" ? (data.web_sessions || []).filter((s) => s.provider === p.id) : profiles(p);
    const recheckWeb = (row) => row?.status === "unknown" && (row.provider === "aeza" ? row.checked_at : row.last_ok) > 0;
    const webStatus = (row) => recheckWeb(row) ? "hp.savedSession" : sessions[row?.status] || "hp.new";
    const preferred = (list) => list.find((s) => s.account_id === "default") || list[0];
    function login(p, accountId, mode = "login", section = "cabinet") {
      if (streaming()) return toast(t("hp.stream"));
      remember(p, accountId);
      K.openPartnerLogin(p.id, accountId || "default", refresh, { mode, section });
    }
    function connectApi(accountId) {
      if (streaming()) return toast(t("hp.stream"));
      remember({ id: "aeza" }, accountId);
      K.connectAeza(accountId || "default", refresh);
    }
    function card(p) {
      const selected = choices.get(p.id), ref = p.id === "aeza";
      const current = selected ? webProfiles(p).find((row) => row.account_id === selected) : preferred(webProfiles(p));
      const active = current?.status === "active";
      const apiProfile = ref && (selected || current ? profiles(p).find((s) => s.account_id === (selected || current.account_id)) : preferred(profiles(p)));
      const state = webStatus(current);
      const info = div("hp-brand", el("img", { src: brands[p.id], alt: "", class: "hp-logo", width:48, height:48 }), div("hp-stack", el("h3", { text: p.name }),
        div("hp-ips", p.families.map((v) => label("IPv" + v)))));
      const promo = div("hp-offer", div("hp-amount", el("strong", { text: ref ? "+15%" : "−60%" }),
        label(t(ref ? "hp.bonus" : "hp.first"))),
        div("hp-bar", ref ? note(t("hp.period")) : coupon(p.promos[0]),
          textBtn(ref ? "hp.terms" : "hp.offers", () => offers(p))), ref ? null : note(t("hp.promoCheck")));
      const status = div("hp-status", label(t(state), "hp-dot " + (current?.status || "")),
        ref && apiProfile ? note("API · " + t(sessions[apiProfile.status] || "hp.new")) :
          current?.enabled === false ? note(t("hp.paused")) : null);
      const enter = btn(active ? "pt.browser" : recheckWeb(current) ? "hp.checkSession" : current?.status === "expired" ? "hp.relogin" : "hp.signIn",
        () => login(p, selected || current?.account_id, active || recheckWeb(current) ? "browse" : "login"), "tertiary");
      const manage = btn("hp.open", () => dashboard(p, choices.get(p.id) || current?.account_id), "tertiary");
      const start = btn("hp.addExit", () => {
        remember(p, choices.get(p.id) || current?.account_id || apiProfile?.account_id);
        addExit(p.id);
      }, "primary", "plus");
      const foot = div("hp-bar hp-cta", div("hp-buttons", enter, manage), registration(p));
      return el("section", { class: "hp-card hp-" + p.id, "data-partner": p.id }, info, start, promo, status, foot);
    }
    function offers(p) {
      remember(p);
      const list = profiles(p).filter((s) => s.status === "active");
      const available = list.length && data.browser.available && cap(p).visual && !streaming();
      const account = U.select(list.map((s) => ({ v: s.account_id, l: s.account_id })), list.length ? list[0].account_id : "");
      const body = div("hp-form", label(t(p.promos.length ? "hp.cartTerms" : "hp.ref")),
        available && list.length > 1 ? U.field(t("xp.account"), account) : null);
      const d = openDialog({ title: p.name, sub: t(p.promos.length ? "hp.offers" : "hp.terms"), size: "md", icon: "globe", blocks: [body] });
      for (const code of p.promos) {
        body.append(div("hp-code-line", div("hp-stack", coupon(code), note(t(terms[code]))), available ? btn("hp.apply", async () => {
          const id = account.value;
          if (!await confirmDialog({ title: t("hp.applyQ"), text: [p.name, id, code, t(terms[code])].join(" · "), warn: t("hp.safe") })) return;
          await enqueue({ provider: p.id, action: "promo", account_id: id, target: code, visual: true }, d);
        }) : null));
      }
      if (p.promos.length && !available) body.append(note(t(streaming() ? "hp.stream" :
        data.browser.low_memory ? "hp.low" : !data.browser.available || !cap(p).visual ? "xp.off" : "hp.needLogin")));
      d.setFoot([registration(p), p.promos.length && !list.length ? btn("hp.signIn", () => { d.close(); login(p, preferred(webProfiles(p))?.account_id); }, "primary") : null]);
    }
    function dashboard(p, selectedAccount) {
      remember(p, selectedAccount);
      if (streaming()) { toast(t("hp.stream")); return; }
      const c = cap(p), list = profiles(p), isApi = c.mode === "api", ready = isApi || data.browser.available;
      const account = U.input({ value: selectedAccount || preferred(list)?.account_id || "default", max: 40, mono: true });
      account.pattern = "[a-z][a-z0-9_\\-]{0,39}";
      account.required = true;
      const canEstimate = isApi && p.id === "aeza";
      const visual = check("hp.visual", c.visual, null);
      const session = div("hp-stack"), menu = div("hp-form"), estimate = div("hp-form hp-estimate");
      const profilesBox = el("details", { class: "hp-help" }, el("summary", { text: t("hp.profiles") }),
        U.field(t("xp.account"), account), note(t("hp.badProfile")));
      const ids = [...new Set([...webProfiles(p), ...list].map((s) => s.account_id))];
      if (ids.length) profilesBox.append(div("hp-ips", ids.map((id) => el("button", {
        class: "hp-link", type: "button", text: id, onclick: () => { account.value = id; home(); } }))));
      const hub = div("hp-form", menu, profilesBox);
      const d = openDialog({ title: p.name, sub: t("hp.open"), size: "md", icon: "server", autoFocus: false, blocks: [hub, estimate] });
      const cancel = btn("hp.back", () => home());
      let revision = 0;
      function home() {
        revision++;
        estimate.replaceChildren();
        estimate.hidden = true;
        hub.hidden = false;
        d.setFoot([]);
        const profile = list.find((s) => s.account_id === account.value);
        const web = webProfiles(p).find((s) => s.account_id === account.value);
        if (profile || web) remember(p, account.value);
        const connect = (fn) => {
          if (!account.checkValidity()) { profilesBox.open = true; account.reportValidity(); return; }
          d.close();
          fn(account.value);
        };
        session.replaceChildren(div("hp-bar", label(t(webStatus(web)), "hp-dot " + (web?.status || "")),
          btn(recheckWeb(web) ? "hp.checkSession" : web ? "hp.relogin" : "hp.signIn",
            () => connect((id) => login(p, id, recheckWeb(web) ? "browse" : "login")), web?.status === "active" ? "tertiary" : "primary")));
        if (isApi) {
          session.append(div("hp-bar", label(t("hp.api") + " · " + t(sessions[profile?.status] || "hp.new")),
            btn(profile ? "hp.apiReplace" : "hp.apiConnect", () => connect(connectApi))));
          if (profile?.status !== "active") session.append(note(t("hp.apiHelp")));
        }
        const options = el("details", { class: "hp-help" }, el("summary", { text: t("hp.settings") }));
        if (c.visual) options.append(visual, note(t("hp.light")));
        const buttons = div("hp-actions", btn("pb.methods", () => {
          if (!account.checkValidity()) { profilesBox.open = true; account.reportValidity(); return; }
          if (!streaming()) K.openPartnerBilling(p.id, account.value);
        }, "tertiary", "shield-check"));
        for (const v of ["services", "balance", "invoices", "session_check"]) {
          if (!c.actions.includes(v)) continue;
          const read = btn(isApi && v === "session_check" ? "hp.checkKey" : actions[v], () => {
            if (!account.checkValidity()) { profilesBox.open = true; account.reportValidity(); return; }
            enqueue({ provider: p.id, account_id: account.value, action: v,
              visual: !!c.visual && visual.querySelector("input").checked }, d);
          });
          read.disabled = !ready || (isApi && !profile);
          buttons.append(read);
        }
        const open = (key, v) => btn(key, () => {
          if (!account.checkValidity()) { profilesBox.open = true; account.reportValidity(); return; }
          if (streaming()) return toast(t("hp.stream"));
          section(v, key);
        });
        buttons.prepend(btn("pt.browser", () => connect((id) => login(p, id, "browse")), "tertiary", "globe"));
        if (isApi) buttons.prepend(btn("hp.aeStart", () => connect((id) => K.openNodeAdd({ provider: p.id, profile: id })), "primary"));
        buttons.append(open("hp.inbox", "tickets"));
        if (canEstimate) buttons.append(open("hp.costVps", "cost_vps"), open("hp.costIp", "cost_ip"));
        const extra = div("hp-actions");
        for (const [v, key] of Object.entries(websiteTasks)) if (v !== "tickets") extra.append(open(key, v));
        menu.replaceChildren(session, buttons);
        if (!isApi && (data.browser.low_memory || !ready)) menu.append(note(t(data.browser.low_memory ? "hp.low" : "xp.off")));
        menu.append(el("details", { class: "hp-help" }, el("summary", { text: t("hp.more") }), extra));
        if (profile || c.visual) menu.append(options);
        if (account.value !== "default" && account.checkValidity()) menu.prepend(note(t("xp.account") + " · " + account.value));
        if (!profile) return;
        const keep = check(isApi ? "hp.apiKeep" : "hp.keep", profile.enabled, async (ev) => {
          const input = ev.target;
          input.disabled = true;
          try {
            const res = await api.session({ provider: p.id, account_id: profile.account_id, enabled: input.checked });
            if (!res.ok) throw new Error();
            profile.enabled = input.checked;
            if (menu.isConnected && !hub.hidden) home();
            refresh();
          } catch (_) { input.checked = profile.enabled; toast(t("xp.failure")); }
          finally { input.disabled = false; }
        });
        options.append(keep, note(t(isApi ? "hp.apiNote" : "hp.keepHint")));
        if (profile.checked_at) options.append(note(t("hp.last", { time: when(profile.checked_at) })));
      }
      // Only send partner-specific reads after a deliberate user action. A stale
      // response cannot change the selected account, open a draft or send a reply.
      function services(task, rev) {
        const id = account.value, base = { provider: p.id, account_id: id };
        const current = () => alive && rev === revision && estimate.isConnected && account.value === id && !streaming();
        const manual = div("hp-stack"), work = div("hp-form"), output = div("hp-stack");
        const message = el("div", { class: "hp-stack", role: "status", "aria-live": "polite" });
        let seq = 0, sending = false;
        function showError(code, sent) {
          const reasons = { stale: "hp.stale", expired: "hp.stale", unverified: "hp.checkThread",
            invalid: "hp.invalid", disabled: "hp.apiDisabled", not_found: "hp.noTicket",
            login_required: isApi ? "hp.apiLogin" : "xp.login", blocked: "hp.blocked",
            layout_changed: "xp.layout", captcha_required: "xp.captcha", busy: "xp.busy", unsupported: "hp.limited" };
          message.replaceChildren(label(t(reasons[code] || (sent ? "hp.checkThread" : "xp.failure")), "gx-hint gx-hint--bad"));
        }
        function clear() {
          seq++; message.replaceChildren(); output.replaceChildren();
        }
        async function call(body, method = "options") {
          if (!current() || !account.reportValidity() || sending) return;
          const n = ++seq, post = body.step === "confirm";
          if (post) sending = true;
          message.replaceChildren(note(t("hp.loading")));
          try {
            const r = await api[method]({ ...base, ...body });
            if (n !== seq || !current()) return;
            if (!r.ok) { showError(r.code, post); return; }
            message.replaceChildren();
            return r;
          } catch (err) {
            if (n === seq && current()) showError(err.code, post);
          } finally { if (post) sending = false; }
        }
        function action(key, fn, kind = "primary") {
          return btn(key, async (ev) => {
            const button = ev.currentTarget;
            if (!current() || sending || button.disabled) return;
            button.disabled = true;
            try { await fn(); } finally { button.disabled = false; }
          }, kind);
        }
        const field = (key, ph, max = 253) => {
          const node = U.input({ mono: true, max, ph });
          node.required = true;
          node.addEventListener("input", clear);
          work.append(U.field(t(key), node));
          return node;
        };
        const page = (step, extra) => call({ step, ...extra }, "tickets");
        estimate.append(work, output, message, manual);
        d.setFoot([cancel]);
        if (!account.checkValidity()) { message.append(note(t("hp.badProfile"))); return; }
        const online = isApi && ["dns_a", "add_ipv4"].includes(task);
        const assisted = !(online || task === "tickets");
        // The server selects the pinned public website. It never constructs a link
        // from ticket text, an account alias, or any model-supplied parameter.
        api.options({ ...base, action: "guide", task, lang }).then((r) => {
          if (!current() || !r.ok) return;
          const url = new URL(r.url);
          if (url.protocol !== "https:" || !["my.adminvps.ru", "adminvps.ru", "cloudvps.by",
            "client.cloudvps.by", "my.aeza.net"].includes(url.host) || url.username || url.password) return;
          const link = el("a", { class: "hp-link hp-reg", text: t("hp.website"), href: url.href,
            target: "_blank", rel: "noopener noreferrer", referrerpolicy: "no-referrer" });
          const block = div("hp-stack hp-site", note(r.steps), div("hp-actions",
            btn("pt.browser", () => { if (current()) login(p, id, "browse", task); }, "primary"), link));
          manual.append(assisted ? block : el("details", { class: "hp-help" }, el("summary", { text: t("hp.onSite") }), block));
        }).catch(() => { if (current()) manual.append(note(t("xp.failure"))); });
        if (task === "tickets") {
          work.append(note(t(isApi ? "hp.inboxApi" : "hp.inboxWeb")));
          d.setFoot([cancel, action("hp.loadTickets", () => inbox(1))]);
        } else if (task === "cabinet") {
          work.append(note(t("hp.webManual")));
          if (isApi) d.setFoot([cancel, action("hp.webCheck", async () => {
            const r = await call({ action: "browser" });
            if (r) output.replaceChildren(note(t("hp.reachable")));
          })]);
        } else if (online) {
          work.append(note(t(task === "dns_a" ? "hp.dnsHelp" : "hp.ipHelp")));
          d.setFoot([cancel, action("hp.getOptions", loadTargets)]);
        } else if (task === "buy_domain" || task === "dns_a") {
          const input = field("hp.fqdn", "vpn.example.org");
          const lookup = task === "dns_a";
          const checkName = async () => {
            if (!input.reportValidity()) return;
            const name = input.value.trim().toLowerCase();
            if (!lookup && !isApi) { output.replaceChildren(coupon(name)); return; }
            const r = await call(lookup ? { action: "resolve", domain: name } : { action: "domain_check", target: name });
            if (!r) return;
            output.replaceChildren(label(r.domain));
            if (lookup) output.append(note(r.addresses.join(", ") || t("hp.noA")));
            else {
              output.append(note(t(r.available === true ? "hp.free" : r.available === false ? "hp.taken" : "hp.unknown")));
              if (r.premium) output.append(note(t("hp.premium")));
              if (r.price && r.currency) output.append(note(t("hp.annual", { amount: r.price + " " + r.currency })));
            }
          };
          d.setFoot([cancel, action(lookup ? "hp.lookup" : isApi ? "hp.domainCheck" : "hp.copyDomain", checkName)]);
        } else {
          const target = field("hp.vps", "VPS-123", 96);
          const oldIp = task === "change_ip" ? field("hp.currentIp", "203.0.113.1", 15) : null;
          d.setFoot([cancel, action("hp.makeDraft", () => {
            if (!target.reportValidity() || (oldIp && !oldIp.reportValidity())) return;
            const text = t(oldIp ? "hp.requestSwap" : "hp.requestIp", { target: target.value.trim(), ip: oldIp ? oldIp.value.trim() : "" });
            output.replaceChildren(note(t("hp.manualOnly")), div("hp-ticket", label(text), U.copyIcon(text, { aria: t("c.copy") })));
          })]);
        }

        async function loadTargets() {
          const dns = task === "dns_a";
          const r = await call({ action: dns ? "domain_choices" : "ipv4_choices" });
          if (!r) return;
          if (!r.items.length) { output.replaceChildren(note(t("hp.noOption"))); return; }
          const options = r.items.map((x) => ({ v: x.id, l: x.name + (dns ? "" : " · #" + x.id) }));
          const target = U.select(options, options[0].v, clear);
          if (r.truncated) work.append(note(t("hp.first50")));
          work.append(U.field(t(dns ? "hp.zone" : "hp.vps"), target));
          const name = field("hp.fqdn", "vpn.example.org");
          const ip = dns ? field("hp.newIp", t("hp.newIp"), 15) : null;
          if (dns) work.append(div("hp-bar", action("hp.records", async () => {
            const doc = await call({ action: "records", target: target.value });
            if (doc) output.replaceChildren(...(doc.items.length ? doc.items.map((x) => note(x.name)) : [note(t("hp.noA"))]));
          }, "tertiary"), action("hp.lookup", async () => {
            if (!name.reportValidity()) return;
            const doc = await call({ action: "resolve", domain: name.value.trim() });
            if (doc) output.replaceChildren(note(doc.addresses.join(", ") || t("hp.noA")));
          }, "tertiary")));
          d.setFoot([cancel, action("hp.toReview", () => {
            if (!current() || !name.reportValidity() || (ip && !ip.reportValidity())) return;
            return enqueue({ ...base, action: task, target: target.value, domain: name.value.trim(),
              ...(ip ? { ipv4: ip.value.trim() } : {}) }, d);
          })]);
        }
        async function inbox(number) {
          const list = await page("list", { page: number });
          if (!list) return;
          work.replaceChildren(note(t(isApi ? "hp.inboxApi" : "hp.inboxWeb")));
          output.replaceChildren();
          if (!list.items.length) output.append(note(t("hp.noTickets")));
          for (const row of list.items) {
            const status = row.unread ? "hp.unread" : row.status === "open" ? "hp.inProgress" : "hp.closed";
            output.append(el("button", { type: "button", class: "hp-job hp-thread", onclick: () => thread(row.id, number) },
              div("hp-stack", label("#" + row.id + " · " + row.subject), note(t(status)))));
          }
          d.setFoot([cancel, number > 1 ? action("hp.prev", () => inbox(number - 1), "tertiary") : null,
            list.next_page ? action("hp.next", () => inbox(list.next_page)) : null]);
        }
        async function thread(ticket_id, number) {
          const doc = await page("read", { ticket_id });
          if (!doc) return;
          work.replaceChildren(el("strong", { text: "#" + ticket_id + " · " + doc.ticket.subject }));
          output.replaceChildren();
          const messages = div("hp-messages");
          for (const msg of doc.messages) {
            const mine = msg.author === "customer";
            messages.append(div("hp-ticket" + (mine ? " mine" : ""),
              note(t(mine ? "hp.customer" : "hp.support") + " · " + when(msg.created_at)),
              label(msg.text, "hp-text"), msg.files_count ? note(t("hp.files", { n: msg.files_count })) : null));
          }
          work.append(messages);
          messages.scrollTop = messages.scrollHeight;
          const back = action("hp.backList", () => inbox(number), "tertiary");
          if (!doc.can_reply) {
            work.append(note(t(doc.truncated ? "hp.shortThread" : "hp.readOnly")));
            d.setFoot([back]); return;
          }
          const text = U.input({ tag: "textarea", rows: 4, max: 4096, ph: t("hp.answer") });
          text.required = true;
          text.addEventListener("input", clear);
          work.append(U.field(t("hp.answer"), text), note(t("hp.noSecrets")));
          const refreshThread = action("hp.reload", () => thread(ticket_id, number));
          const submit = action("hp.previewReply", async () => {
            const body = { ticket_id, revision: doc.revision, text: text.value };
            if (body.text.trim().length < 3) { showError("invalid"); return; }
            const draft = await page("prepare", body);
            if (!draft || !current() || text.value !== body.text) return;
            if (draft.text !== body.text || draft.revision !== body.revision || draft.ticket_id !== ticket_id ||
                draft.account_id !== id || draft.provider !== p.id) { showError("stale"); return; }
            const approved = await confirmDialog({ title: t("hp.sendQ"), okLabel: t("hp.send"),
              text: p.name + " · " + id + " · #" + ticket_id + " · " + draft.subject, list: [draft.text],
              warn: t("hp.sendHint") });
            if (!approved || !current() || text.value !== body.text) return;
            text.readOnly = true;
            const sent = await page("confirm", { ...body, draft_id: draft.draft_id, approval_id: draft.approval_id });
            if (!current()) return;
            // A lost response must never lead to an automatic retry.
            if (sent) { text.value = ""; message.replaceChildren(note(t("hp.sent"))); }
            d.setFoot([back, refreshThread]);
          });
          d.setFoot([back, submit]);
        }
      }
      // Estimates are isolated from the job/confirmation path, including stale replies.
      function section(value, key) {
        const rev = ++revision, vps = value === "cost_vps";
        hub.hidden = true;
        estimate.hidden = false;
        estimate.replaceChildren(el("strong", { text: t(key) }));
        if (Object.prototype.hasOwnProperty.call(websiteTasks, value)) { services(value, rev); return; }
        const action = vps ? "order" : "change_ip";
        const controls = div("hp-fields"), truncated = div("hp-stack");
        const status = el("div", { class: "hp-stack", role: "status" });
        const count = U.input({ value: 1, im: "numeric", num: true });
        count.required = true;
        count.pattern = "[1-9][0-9]*";
        const available = (c.order_terms || []).filter((v) => Object.prototype.hasOwnProperty.call(periods, v));
        const term = U.select(available.map((v) => ({ v, l: t(periods[v]) })), available.includes("hour") ? "hour" : available[0], clear);
        let target, query = 0;
        const load = btn("hp.getOptions", calculate, "primary");
        const show = btn("hp.calculate", calculate, "primary");
        function clear() {
          query++;
          status.replaceChildren();
          show.disabled = false;
          count.setCustomValidity("");
          d.setFoot([cancel, show]);
        }
        count.addEventListener("input", clear);
        estimate.append(note(t(vps ? "hp.orderHint" : "hp.ipHint")), truncated, controls, status);
        d.setFoot([cancel, load]);
        async function calculate() {
          if (!alive || rev !== revision || streaming() || !account.reportValidity()) return;
          const id = account.value, seq = ++query, button = target ? show : load;
          const body = { account_id: id, action, step: target ? "preview" : "choices" };
          if (target) {
            if (vps) {
              count.setCustomValidity(Number.isSafeInteger(Number(count.value)) && Number(count.value) > 0 ? "" : t("hp.whole"));
              if (!count.reportValidity()) return;
              body.term = term.value || "hour";
            }
            Object.assign(body, { id: Number(target.value), count: Number(count.value) });
          }
          button.disabled = true;
          status.replaceChildren(note(t("hp.calculating")));
          let r;
          // request() throws ApiError for HTTP 200 with ok:false as well.
          try { r = await api.estimate(body); } catch (err) { r = { code: err.code || "unavailable" }; }
          if (!alive || !estimate.isConnected || rev !== revision || seq !== query || id !== account.value || streaming()) return;
          button.disabled = false;
          status.replaceChildren();
          if (r.ok !== true) {
            const errors = { login_required: "hp.apiLogin", disabled: "hp.apiDisabled", unavailable: "hp.apiDown",
              not_available: "hp.noOption", layout_changed: "hp.invalidPrice", timeout: "xp.timeout", busy: "xp.busy" };
            const key = Object.prototype.hasOwnProperty.call(errors, r.code) ? errors[r.code] : "hp.invalidPrice";
            status.append(label(t(key), "gx-hint gx-hint--bad"));
          } else if (!target) {
            truncated.replaceChildren();
            if (r.truncated) truncated.append(note(t("hp.first50")));
            if (!r.items.length) { status.append(note(t("hp.noOption"))); return; }
            target = U.select(r.items.map((item) => ({ v: item.id, l: item.name + " · #" + item.id })), undefined, clear);
            controls.append(U.field(t(vps ? "hp.plan" : "hp.service"), target));
            if (vps) {
              if (available.length) controls.append(U.field(t("hp.term"), term));
              controls.append(U.field(t("hp.quantity"), count));
            }
            d.setFoot([cancel, show]);
          } else {
            const amount = (v) => (lang === "ru" ? v.replace(".", ",") : v) + " " + r.currency;
            const total = t("hp.approx", { amount: amount(r.price) });
            status.append(el("strong", { text: total }));
            if (vps && r.term === "hour") status.append(note(t("hp.hourWarn")));
            if (r.count > 1) status.append(note(r.count + " × " + amount(r.unit_price)));
            if (vps && available.includes(body.term) && body.term === r.term && r.count === body.count) {
              const draft = btn("hp.prepare", () => {
                if (rev !== revision || seq !== query || account.value !== id || streaming()) return;
                enqueue({ provider: p.id, action, account_id: id, target: "vps-" + body.id,
                  count: body.count, term: body.term }, d);
              }, "primary");
              d.setFoot([cancel, draft]);
            }
          }
        }
      }
      account.addEventListener("input", home);
      home();
    }
    async function enqueue(body, d) {
      if (!alive || streaming()) return;
      if (busy) return toast(t("xp.busy"));
      busy = true;
      try {
        const res = await api.enqueue(body);
        if (!res.ok || !res.job) { toast(t(codes[res.code] || "xp.failure")); return; }
        if (!alive) return;
        if (d) d.close();
        chosen = res.job.job_id;
        follow = true;
        data.jobs = [res.job].concat(data.jobs.filter((j) => j.job_id !== chosen));
        render();
        monitor.scrollIntoView({ block: "nearest" });
        refresh();
        if (body.visual && pending(res.job) && visible() && !streaming()) K.openPartnerViewer(res.job.job_id, "read", displayName(res.job));
      } catch (err) { toast(t(codes[err.code] || "xp.failure")); }
      finally { busy = false; }
    }
    const canApprove = (j) => j && j.state === "awaiting" && j.can_approve === true &&
      typeof j.approval_id === "string" && /^[0-9a-f]{64}$/.test(j.approval_id) && j.price && j.currency && j.target &&
      (!option(j) || j.label && j.domain && (j.action !== "dns_a" || j.ipv4)) &&
      (!aezaOrder(j) || j.label && Object.prototype.hasOwnProperty.call(periods, j.term) && Number.isSafeInteger(j.count) && j.count > 0);
    async function decide(j, approve) {
      if (approve) {
        if (streaming() || !canApprove(j)) return;
        const card = aezaOrder(j) ? {
          title: t("hp.payTitle"), text: t("hp.approx", { amount: j.price + " " + j.currency }),
          list: [t("hp.apiAccount") + " · " + j.account_id, j.label + " (" + j.target + ") × " + j.count,
            t("hp.term") + " · " + t(periods[j.term])], warn: warning(j),
        } : option(j) ? {
          title: t(actions[j.action]), text: displayName(j) + " · " + j.account_id,
          list: [j.label, j.action === "dns_a" ? j.domain + " → " + j.ipv4 : "#" + j.target + " · " + j.domain],
          warn: warning(j),
        } : { title: t("xp.confirm"), text: describe(j), warn: t("xp.bind") };
        if (!await confirmDialog({ ...card, danger: true })) return;
      }
      if (!alive || streaming()) return;
      const body = { job_id: j.job_id, approve };
      if (approve) {
        const latest = find(j.job_id);
        if (!canApprove(latest) || latest.approval_id !== j.approval_id) { toast(t("xp.changed")); refresh(); return; }
        body.approval_id = j.approval_id;
      }
      try {
        const reply = await api.decide(body);
        if (!reply.ok) throw new Error();
        refresh();
      } catch (err) {
        if (err.code === "stale") { toast(t("xp.changed")); refresh(); }
        else report();
      }
    }
    function row(j) {
      const kind = j.source === "keepalive" ? "hp.background" : j.source === "panel" ? "hp.user" : "hp.agent";
      const name = data.partners.find((p) => p.id === j.provider);
      return el("button", { type: "button", class: "hp-job", "aria-pressed": String(j.job_id === chosen), onclick: () => {
        follow = false; chosen = j.job_id; render(); monitor.scrollIntoView({ block: "nearest" });
      } }, div("hp-stack", label((name ? name.name : j.provider) + " · " + t(actions[j.action])),
        note(when(j.created_at) + " · " + t(kind))), label(t(states[j.state]), "hp-dot " + j.state));
    }
    function explain(j, events) {
      const write = ["order", "delete", "change_ip", "dns_a", "add_ipv4"].includes(j.action);
      const reason = write ? "hp.whyWrite" : j.action === "promo" ? "hp.whyPromo" : j.source === "keepalive" ? "hp.autoWhy" : "hp.why";
      const timeline = el("details", { class: "hp-help", open: detail.querySelector("details[open]") !== null },
        el("summary", { text: t("hp.explain") }), note(t(reason)));
      for (const [idx, e] of events.entries()) {
        if (idx && events[idx - 1].step === e.step) continue;
        let msg = t(e.step === "finished" ? states[j.state] : steps[e.step]);
        if (e.engine !== "local" && views[e.view] && !["finished", "result"].includes(e.step)) msg += " · " + t(views[e.view]);
        timeline.append(div("hp-step", note(new Date(e.ts).toLocaleTimeString(lang)), label(msg)));
      }
      const result = div("hp-stack", el("strong", { text: describe(j) }),
        label(t(j.provider === "aeza" && j.code === "login_required" ? "hp.apiLogin" :
          j.provider === "aeza" && j.code === "unavailable" ? "hp.apiDown" :
          j.code === "unavailable" && data.browser.low_memory ? "hp.low" : codes[j.code] || states[j.state]), "hp-result " + j.state));
      if (["login_required", "captcha_required"].includes(j.code) && !streaming()) {
        const partner = data.partners.find((p) => p.id === j.provider);
        if (partner) result.append(div("hp-bar", partner.id === "aeza" ?
          textBtn("hp.apiConnect", () => connectApi(j.account_id)) : textBtn("hp.relogin", () => login(partner, j.account_id))));
      }
      if (j.code === "payment_required" && !streaming()) result.append(btn("pb.methods",
        () => K.openPartnerBilling(j.provider, j.account_id, { quote: j }), "primary"));
      if (j.state === "awaiting" && !streaming()) {
        if (aezaOrder(j) || option(j)) result.append(note(warning(j)));
        result.append(note(t("xp.until", { time: when(j.expires_at) })));
        const buttons = [btn("xp.reject", () => decide(j, false))];
        if (canApprove(j)) buttons.push(btn(aezaOrder(j) ? "hp.review" : "c.confirm", () => decide(j, true), "primary"));
        else result.append(note(t("xp.quote")));
        result.append(U.btns(buttons));
      }
      detail.replaceChildren(result, timeline);
    }
    let resultRequest = 0;
    async function loadResults() {
      const request = ++resultRequest;
      if (!archive.open || streaming() || !visible()) return;
      try {
        const doc = await api.pilot({op:"results"});
        if (!doc.ok || !Array.isArray(doc.results)) throw new Error();
        if (request !== resultRequest || !archive.open || streaming() || !visible()) return;
        const rows = doc.results.map(job => {
          const labelKey = {done:job.verified ? "hp.vDone" : "hp.oldResult", failed:"hp.vFailed", cancelled:"xp.cancelled"};
          const title = [displayName(job), job.product === "govless" ? "goVLESS" : "goAmnezia",
            job.mode === "pro" ? "Pro" : "Lite"].join(" · ");
          return el("button", {type:"button", class:"hp-job", onclick:() => {
            if (!streaming()) K.openNodeAdd({pilotId:job.job_id});
          }}, div("hp-stack", label(title), note(when(job.updated_at))),
            label(t(labelKey[job.state] || "hp.manualVps"), "hp-dot " + (job.verified === false ? "unknown" : job.state)));
        });
        results.replaceChildren(...(rows.length ? rows : [note(t("hp.noResults"))]));
      } catch (_) {
        if (request === resultRequest && visible() && !streaming())
          results.replaceChildren(note(t("hp.vOffline")), btn("c.retry", loadResults));
      }
    }
    async function pilotStatus() {
      if (streaming()) { pilotKey = ""; pilotLive = false; pilotBox.replaceChildren(); return; }
      if (pilotLoading) return;
      pilotLoading = true;
      try {
        const { job } = await api.pilot({ op: "status" });
        if (!visible() || streaming()) return;
        const seen = K.pilotViewed(job);
        const key = JSON.stringify(job && [job.job_id, job.provider, job.account_id, job.product, job.mode, job.domain, job.state, job.step, job.reviewed, job.order_id, job.next_check, job.quote, job.paid_risk, job.traffic_ok, job.shield_ok, job.goinstall_ok, job.code, seen]);
        if (key === pilotKey) return;
        pilotKey = key;
        pilotBox.replaceChildren();
        pilotLive = !!job && ["choose", "awaiting", "trust", "running", "ip_wait", "funding"].includes(job.state);
        if (data) renderLive();
        if (archive.open && !pilotLive) loadResults();
        if (!job || seen) return;
        const recover = job.state === "recoverable" && !job.reviewed;
        const waiting = ["login", "ready"].includes(job.state);
        const recheck = job.node_id && ["check_failed", "protection_failed"].includes(job.code);
        const incomplete = recheck || job.traffic_ok !== true || job.shield_ok !== true || job.goinstall_ok !== true;
        const status = { login: "hp.signIn", ready: "hp.readyVps", recoverable: job.reviewed ? "hp.manualVps" : recheck ? "hp.paidNode" : "hp.paid",
          funding: "pb.pending", ip_wait: "hp.aePaused", choose: "hp.vChoose", awaiting: "hp.vAwait", trust: "hp.vTrust", running: "hp.vRun",
          done: incomplete ? "hp.oldResult" : "hp.vDone", failed: job.reviewed ? "hp.manualVps" : "hp.vFailed", cancelled: "xp.cancelled", review: job.reviewed ? "hp.vChecked" : "xp.review" };
        const open = () => { if (!streaming()) K.openNodeAdd({ pilotId: job.job_id }); };
        const active = pilotLive || recover || waiting;
        const order = job.step === "order" && job.state === "running" ?
          job.order_id ? "pt.accepted" : job.paid_risk ? "pt.approved" : "pt.verifyTotal" : null;
        const title = [displayName(job), job.account_id, job.mode === "pro" ? (job.product === "govless" ? "goVLESS Pro TLS" : "goAmnezia Pro") + " · " + (job.domain || "") : job.product === "govless" ? "goVLESS Lite" : "goAmnezia Pro Lite",
          job.count > 1 && t("hp.batch", { position: job.position, count: job.count }), "#" + job.job_id].filter(Boolean).join(" · ");
        const renewal = job.quote?.renewal && job.paid_risk ? t("hp.renewal", { amount: job.quote.renewal + " " + job.quote.currency, term: t(job.quote.term === "hour" ? "pt.hour" : "pt.month") }) : "";
        const action = recover ? recheck ? "hp.recheck" : "pt.resume" : job.state === "awaiting" ? "pt.toConfirm" : active ? "hp.resume" : "hp.resultVps";
        pilotBox.append(div("hp-bar", div("hp-stack", el("strong", { text: title }),
          note(t(job.step === "dns" && job.state === "running" ? "pv.dns" : order || status[job.state] || "xp.unknown")), renewal ? note(renewal) : null,
          job.next_check ? note(t("hp.nextCheck", { time: when(job.next_check) })) : null), div("hp-bar",
            recover ? btn("hp.service", () => login({ id: job.provider }, job.account_id, "browse", "services")) : null,
            pilotLive && job.state !== "funding" ? btn("hp.view", () => { if (!streaming() && pilotLive) K.openPartnerViewer(job.job_id, "pilot", displayName(job), open); }) : null,
            btn(action, open, active ? "primary" : "tertiary"))));
      } catch (_) { if (visible() && !streaming() && !pilotBox.childNodes.length) {
        pilotKey = "";
        pilotBox.append(note(t("hp.vOffline")));
      } } finally { pilotLoading = false; }
    }
    let frameSeq = 0, preview, previewGeneration = 0, previewTimer, liveKey = "";
    function clearPlayer() {
      liveKey = "";
      previewGeneration++;
      clearTimeout(previewTimer);
      preview = null;
      frameSeq = 0;
      watch.replaceChildren();
    }
    function canRepeat(j) {
      return !streaming() && !pending(j) && !data.jobs.some(pending) && ["adminvps", "cloudvps"].includes(j.provider) &&
        ["session_check", "services", "invoices", "balance"].includes(j.action) &&
        data.browser.available && data.browser.capabilities[j.provider]?.visual &&
        data.sessions.some((s) => s.provider === j.provider && s.account_id === j.account_id && s.status === "active");
    }
    function show(j, events) {
      explain(j, events);
      if (canRepeat(j)) {
        const keys = { session_check: "hp.watchLogin", services: "hp.watchServices", balance: "hp.watchBalance", invoices: "hp.watchInvoices" };
        detail.append(btn(keys[j.action], () => {
          if (visible() && canRepeat(j) && j.job_id === shown) enqueue({
            provider: j.provider, account_id: j.account_id, action: j.action, visual: true,
          });
        }, "tertiary", "eye"));
      }
    }
    function renderLive() {
      const current = data.jobs.find((j) => j.state === "running") || data.jobs.find((j) => j.state === "queued");
      const key = JSON.stringify([current?.job_id, current?.state, streaming(), pilotLive]);
      if (liveKey === key) return;
      clearPlayer();
      liveKey = key;
      if (streaming()) return watch.append(note(t("hp.stream")));
      if (!current) return watch.append(note(t(pilotLive ? "hp.vRunning" : "hp.idle")));
      const bar = div("hp-bar", label([displayName(current), t(actions[current.action])].join(" · ")));
      watch.append(bar);
      if (current.provider === "aeza" || current.visual === false) return watch.append(note(t(current.provider === "aeza" ? "hp.apiNote" : "hp.fast")));
      bar.append(btn("hp.view", () => {
        if (!streaming() && liveKey === key) K.openPartnerViewer(current.job_id, "read", displayName(current));
      }, "tertiary", "eye"));
      showPreview(current, previewGeneration);
    }
    async function showPreview(j, gen) {
      const current = () => visible() && !streaming() && gen === previewGeneration;
      if (!current() || j.provider === "aeza") return;
      try {
        const result = await api.view({ kind: "read", job_id: j.job_id, after: frameSeq });
        if (!current()) return;
        if (!result.active) {
          watch.replaceChildren(note(t("hp.idle")));
          return;
        }
        if (result.has_frame === false && preview) { preview.remove(); preview = null; }
        const frames = result.frames || [], frame = frames[frames.length - 1];
        if (frame && frame.seq > frameSeq && typeof frame.image === "string") {
          frameSeq = frame.seq;
          if (!preview) {
            preview = el("img", { class: "hp-preview", alt: t("hp.watch") });
            watch.append(preview);
          }
          preview.src = "data:image/jpeg;base64," + frame.image;
        }
      } catch (_) { if (!pending(j)) return; }
      if (current()) previewTimer = setTimeout(() => showPreview(j, gen), 1200);
    }
    let shown = "", detailTimer;
    function inspect(j) {
      const key = JSON.stringify([j.job_id, j.state, j.code, j.can_approve, j.approval_id, streaming(), !!canRepeat(j)]);
      if (detailKey === key) return;
      detailKey = key;
      clearTimeout(detailTimer);
      if (shown !== j.job_id) {
        shown = j.job_id;
        detail.replaceChildren();
      }
      show(j, j.events || []);
      const load = async () => {
        if (!visible() || detailKey !== key) return;
        try {
          const v = await api.live(j.job_id);
          if (!alive || detailKey !== key) return;
          if (!v.ok) throw new Error();
          show(v.job, v.events || []);
          if (pending(v.job)) detailTimer = setTimeout(load, v.job.state === "running" ? 350 : 750);
          else if (pending(j)) refresh();
        } catch (_) {
          if (alive && detailKey === key) { detailKey = ""; report(); }
        }
      };
      load();
    }
    function renderTrials() {
      const list = streaming() ? [] : data.hourly_exits || [];
      const key = JSON.stringify(list);
      if (trialKey === key) return;
      trialKey = key;
      trials.hidden = !list.length;
      trials.replaceChildren(...list.map((r) => {
        const labels = { no_saving: "hp.aeKeep", no_price: "hp.aeUnknown", gap: "hp.aeGap" };
        const text = r.state === "offer" ? t("hp.aeOffer", { month: r.monthly, total: r.thirty_days, currency: r.currency }) :
          r.state === "testing" ? t("hp.aeProgress", { hours: Math.floor(r.stable / 3600), count: r.count }) : t(labels[r.state] || "hp.aeUnknown");
        const extra = r.state === "offer" ? div("hp-bar", note(t("hp.aeAction")),
          btn("hp.aeOpen", () => login({ id: "aeza" }, r.account, "browse"), "primary")) : null;
        return div("hp-pilot", div("hp-stack", el("strong", { text: "Aeza · " + r.label + " · " + r.name }),
          note(text), extra, r.last ? note(t("hp.last", { time: when(r.last) })) : null));
      }));
    }
    function renderCards() {
      const key = JSON.stringify([data.browser, data.sessions, data.web_sessions, data.partners, streaming(), [...choices]]);
      if (key !== cardsKey) {
        cards.replaceChildren(...data.partners.filter((p) => Object.prototype.hasOwnProperty.call(brands, p.id)).map(card));
        cardsKey = key;
      }
    }
    function render() {
      archive.hidden = streaming();
      if (archive.hidden) { archive.open = false; results.replaceChildren(); }
      renderTrials();
      renderCards();
      const jobs = data.jobs;
      activity.hidden = false;
      renderLive();
      const newest = jobs.find((j) => j.state === "running") || jobs.find((j) => j.state === "queued") || jobs[0];
      if ((follow || !find(chosen)) && newest) chosen = newest.job_id;
      latest.hidden = follow || !newest || newest.job_id === chosen;
      const lkey = JSON.stringify([chosen, jobs.map((j) => [j.job_id, j.state])]);
      if (logKey !== lkey) {
        const y = log.scrollTop;
        log.replaceChildren(...(jobs.length ? jobs.map(row) : [note(t("xp.empty"))]));
        log.scrollTop = y;
        logKey = lkey;
      }
      if (find(chosen)) inspect(find(chosen));
      else {
        detailKey = ""; shown = ""; detail.replaceChildren();
      }
    }
    async function refresh() {
      clearTimeout(pollTimer);
      if (!visible()) return;
      pilotStatus();
      const rev = ++version;
      if (fetching) return;
      fetching = true;
      try {
        const next = await api.list();
        if (!alive || rev !== version || !visible()) return;
        if (!next.ok || !Array.isArray(next.jobs)) throw new Error();
        data = next;
        render(); issue.textContent = "";
      } catch (_) { if (alive) report(); }
      finally {
        fetching = false;
        if (visible()) pollTimer = setTimeout(refresh, version !== rev ? 0 : data && data.jobs.some(pending) ? 1500 : 2000);
      }
    }
    async function lease() {
      if (!visible()) return;
      try { await api.watch(); } catch (_) { if (alive) report(); }
      if (visible()) watchTimer = setTimeout(lease, 12000);
    }
    function pause() {
      clearTimeout(pollTimer); clearTimeout(watchTimer); clearTimeout(detailTimer);
      clearPlayer(); detailKey = ""; version++;
    }
    function visibility() {
      pause();
      if (visible()) { refresh(); lease(); }
    }
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("kaskad:exit-result-viewed", pilotStatus);
    stop = () => {
      alive = false;
      pause();
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("kaskad:exit-result-viewed", pilotStatus);
    };
    visibility();
  }
  K.part("partners", { build, leave });
})(window.KaskadPanel);
