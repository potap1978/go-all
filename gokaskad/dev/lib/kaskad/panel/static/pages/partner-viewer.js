/* Chrome tab for login and the current operation. Never buffer or replay frames. */
(function (K) {
  "use strict";
  const { el, t, icon, openDialog } = K;
  const paused = () => !!window.KaskadStream?.on;
  const steps = { catalog: "pv.catalog", configure: "pv.configure", cart: "pv.cart", order: "pv.order",
    provision: "pv.provision", access: "pv.access", ip_check: "nd.iwRunning", dns: "pv.dns", ssh: "pv.ssh", install: "pv.install", bind: "pv.bind",
    check: "pv.check", request: "pv.request", render: "pv.render", inspect: "pv.inspect", frame: "pv.inspect" };
  const states = { recoverable: "pt.resume", login: "pt.login", ready: "pt.queued", funding: "pb.pending", ip_wait: "nd.iwPaused", choose: "pv.choose", awaiting: "pv.awaiting", trust: "pv.trust", done: "pv.done",
    cancelled: "pv.cancelled", review: "pv.review", failed: "pv.failed", blocked: "pv.failed" };
  function shell(name, domain, mode, onClose) {
    let zoom = 1;
    const live = mode === "live";
    const image = el("img", { class: "pk-screen", draggable: "false", alt: live ? t("pv.title") : t("pb.providerPage", { name }) });
    const pointer = el("span", { class: "pv-pointer", hidden: true, "aria-hidden": true });
    const paper = el("div", { class: "pk-viewport", hidden: true }, image, pointer);
    const badge = el("span", { class: "pv-badge", text: t(live ? "pv.live" : "pv.private") });
    const line = el("div", { class: "pv-line", role: "status", text: t(live ? "pv.start" : "pb.wait") });
    const resolution = el("span", { class: "pv-dim" });
    const msg = el("div", { class: "pk-status" }, el("span", { class: "pv-spin" }), el("span", { text: line.textContent }));
    const stage = el("div", { class: "pv-stage" }, paper, msg);
    const domainEl = el("div", { class: "pv-origin" }, icon("lock", 15), el("span", { text: domain }));
    const ctrl = (key, text, fn) => el("button", { type: "button", class: "pv-btn", title: t(key), "aria-label": t(key), text, onclick: fn });
    const label = ctrl("pv.fit", "100%", () => resize(1));
    const out = ctrl("pv.smaller", "−", () => resize(zoom - .25));
    const add = ctrl("pv.larger", "+", () => resize(zoom + .25));
    const expand = ctrl("pv.full", "⛶", () => {
      const wide = dialog.el.classList.toggle("pv-expanded");
      expand.textContent = wide ? "↙" : "⛶";
      expand.title = t(wide ? "pv.reduce" : "pv.full");
      expand.setAttribute("aria-label", expand.title);
      expand.setAttribute("aria-pressed", String(wide));
    });
    const controls = el("div", { class: "pv-controls" }, out, label, add, expand);
    const bar = el("div", { class: "pv-bar" }, domainEl, controls);
    const status = el("div", { class: "pv-status" }, badge, line, resolution);
    const dialog = openDialog({ title: name, ape: false, size: "1400px", icon: "server", autoFocus: false,
      blocks: [bar, stage, status], onClose: () => { reset(); onClose(); } });
    dialog.el.classList.add("pv-backdrop");
    dialog.box.classList.add("pv-dialog", live ? "pv-live" : "pv-login");
    dialog.box.setAttribute("aria-label", t(live ? "pv.title" : "pb.signin", { name }) + (live ? " · " + name : ""));
    function resize(n) {
      zoom = Math.max(.75, Math.min(3, n));
      stage.style.setProperty("--pv-zoom", String(zoom));
      label.textContent = Math.round(zoom * 100) + "%";
      out.disabled = zoom === .75;
      add.disabled = zoom === 3;
    }
    function reset() {
      image.removeAttribute("src");
      paper.hidden = pointer.hidden = true;
      resolution.textContent = "";
      msg.hidden = false;
    }
    function display(frame) {
      if (!frame || paused()) return;
      image.src = "data:image/jpeg;base64," + frame.image;
      pointer.hidden = true;
      if (frame.focus && live) {
        pointer.style.left = frame.focus[0] + "%";
        pointer.style.top = frame.focus[1] + "%";
        pointer.hidden = false;
      }
      msg.hidden = true;
      paper.hidden = false;
    }
    image.onload = () => {
      if (image.naturalWidth > 0) {
        stage.style.setProperty("--pv-ratio", String(image.naturalWidth / image.naturalHeight));
        resolution.textContent = image.naturalWidth + " × " + image.naturalHeight;
      }
    };
    function describe(text, done) {
      line.textContent = text;
      msg.lastChild.textContent = text;
      msg.classList.toggle("is-end", !!done);
      badge.hidden = !!done;
    }
    return { dialog, image, screen: paper, reset, display, describe, msg, line, stage, bar, domainEl, controls, ctrl, badge };
  }
  // Only provider-neutral step names, timestamps and verified public facts.
  const explanations = { catalog: "pt.whyCatalog", configure: "pt.whyConfigure", cart: "pt.whyCart",
    order: "pt.whyOrder", provision: "pt.whyWait", access: "pt.whyWait", ip_check: "pt.whyIP",
    dns: "pt.whyDns", ssh: "pt.whySSH", install: "pt.whyInstall", bind: "pt.whyBind", check: "pt.whyCheck" };
  const description = (event) => steps[event] || ({ session: "pv.request", queued: "pt.queued",
    started: "pv.start", redirect: "pv.request", result: "pt.result", finished: "pt.result",
    typing: "pv.cart", validate: "pv.inspect", decision: "pv.inspect", quote: "pv.cart" })[event];
  function comment(note) {
    const facts = (note?.reasons || []).filter((v) => ["cheapest", "hourly", "memory"].includes(v));
    if (!facts.length) return null;
    return el("div", { class: "pt-comment" }, el("strong", { text: t("pt.comment") }),
      el("b", { text: note.plan }), el("div", { text: facts.map((x) => t(({ hourly: "pt.hourly", memory: "pt.memory", cheapest: "pt.cheapest" })[x])).join(" ") }));
  }
  function activity(ui, kind, name, host) {
    const side = el("aside", { class: "pt-side", "aria-label": t("pt.progress") });
    const layout = el("div", { class: "pt-layout" });
    ui.stage.replaceWith(layout);
    layout.append(ui.stage, side);
    const toggle = ui.ctrl("pt.progress", "☷", () => {
      side.hidden = !side.hidden;
      toggle.setAttribute("aria-pressed", String(!side.hidden));
    });
    toggle.setAttribute("aria-pressed", "true");
    ui.controls.append(toggle);
    ui.dialog.box.classList.add("pt-activity");
    const report = el("div", { class: "pt-report", hidden: true });
    const summary = el("div", { class: "pt-report pt-summary", hidden: true });
    ui.stage.append(report, summary);
    const open = (ip) => {
      report.hidden = !ip;
      ui.stage.classList.toggle("pt-ip", ip);
      ui.domainEl.lastChild.textContent = ip ? "iwtsy.com" : host;
      account.setAttribute("aria-pressed", String(!ip));
      probe.setAttribute("aria-pressed", String(ip));
    };
    const account = ui.ctrl("pt.cabinet", name, () => open(false));
    const probe = ui.ctrl("nd.iwCheck", "iwtsy.com", () => open(true));
    probe.hidden = true;
    const tabs = el("div", { class: "pt-strip" }, account, probe);
    ui.dialog.box.querySelector(".gx-sheet__tt").replaceWith(tabs);
    open(false);
    let key = "", previous;
    return (v, info) => {
      if (!v) { key = ""; previous = undefined; side.replaceChildren(); return; }
      const next = JSON.stringify([v.state, v.step, v.trail, v.comment, v.ip_check, v.offer, v.has_frame, v.product, v.mode, v.domain, v.accepted, v.confirmed, info]);
      if (next === key) return;
      key = next;
      const checking = v.step === "ip_check" || v.state === "ip_wait";
      probe.hidden = !checking && !v.ip_check;
      if (previous !== checking) open(checking);
      previous = checking;
      if (!probe.hidden) {
        const result = v.ip_check;
        report.replaceChildren(el("strong", { text: "iwtsy.com · " + t("pt.api") }),
          el("div", { text: checking && v.state !== "ip_wait" ? t("nd.iwRunning") :
            Number.isInteger(result?.total) && result.total > 0 ? t("pt.iwReport", { ok: result.ok, total: result.total }) : t("nd.iwPaused") }),
          el("span", { class: "gx-hint", text: t("pt.whyIP") }));
      }
      const trail = el("ol", { class: "pt-trail" });
      for (const event of (v.trail || []).slice().reverse()) {
        const key = event.step === "order" ? "pt.verifyTotal" : description(event.step);
        if (!key) continue;
        const stamp = new Date(event.ts * 1000).toLocaleTimeString([], { hour12: false });
        trail.append(el("li", {}, el("time", { text: stamp }), el("span", { text: t(key) })));
      }
      const why = v.step === "order" && !v.confirmed && !v.paid_risk && v.state === "running" ? "pt.whyCart" :
        v.state === "trust" ? "pt.whyTrust" : v.state === "awaiting" ? "pt.whyHold" :
        v.state === "funding" ? "pb.again" : kind === "read" ? "pt.whyRead" : explanations[v.step];
      const waiting = ["choose", "awaiting", "trust", "ip_wait", "funding", "login", "ready"].includes(v.state);
      summary.hidden = !v.active || v.has_frame || !v.api && !waiting && !v.offer;
      ui.stage.classList.toggle("pt-noimage", !summary.hidden);
      if (!summary.hidden) {
        const offer = v.offer;
        const content = [el("span", { class: "pt-kicker", text: name + (v.api ? " · " + t("pt.api") : "") })];
        if (offer) content.push(el("h3", { text: offer.label }),
          el("strong", { text: offer.price + " " + offer.currency + " · " + t(offer.term === "hour" ? "pt.hour" : "pt.month") }));
        content.push(el("div", { text: info }));
        summary.replaceChildren(el("div", { class: "pt-order" }, content));
      }
      const blocks = [el("div", { class: "pt-kicker", text: t(kind === "pilot" ? "pt.task" : "pt.read") }),
        el("strong", { role: "status", text: info })];
      if (v.active && why) blocks.push(el("div", { class: "gx-hint", text: t(why) }));
      if (kind === "pilot") {
        if (v.product) blocks.push(el("b", { text: v.mode === "pro" ? (v.product === "govless" ? "goVLESS Pro TLS" : "goAmnezia Pro") + " · " + (v.domain || "") : v.product === "govless" ? "goVLESS Lite" : "goAmnezia Pro Lite" }));
        if (v.confirmed || v.paid_risk) blocks.push(el("div", { text: "✓ " + t("pt.approved") }));
        if (v.accepted) blocks.push(el("div", { text: "✓ " + t("pt.accepted") }));
        if (v.offer && v.has_frame) blocks.push(el("div", { text: [v.offer.label, v.offer.price + " " + v.offer.currency,
          t(v.offer.term === "hour" ? "pt.hour" : "pt.month")].join(" · ") }));
      }
      const model = v.offer && v.comment?.plan === v.offer.label ? comment(v.comment) : null;
      if (model) blocks.push(model);
      if (trail.childElementCount) blocks.push(el("b", { class: "pt-kicker", text: t("pt.events") }), trail);
      side.replaceChildren(...blocks);
    };
  }
  function open(key, kind, name, resume) {
    if (paused()) return;
    const host = { AdminVPS: "my.adminvps.ru", "Cloud VPS": "client.cloudvps.by", CloudVPS: "client.cloudvps.by", Aeza: "my.aeza.net" }[name];
    if (!host) return;
    let timer, guard, ended = false, after = 0;
    const ui = shell(name, host, "live", () => {
      ended = true;
      clearTimeout(timer);
      clearInterval(guard);
      document.removeEventListener("visibilitychange", visibility);
    });
    const update = activity(ui, kind, name, host);
    const back = () => {
      if (paused() || !ui.dialog.box.isConnected) return;
      ui.dialog.close();
      if (resume) resume();
      else if (!window.KaskadNodeAdd?.isOpen()) K.openNodeAdd({ pilotId: key });
    };
    let footKey = "", cancelling = false;
    function actions(v) {
      if (kind !== "pilot") return;
      const decline = !!v?.active && v.can_cancel === true && !v.paid_risk && !v.confirmed && !v.accepted;
      const awaiting = v?.state === "awaiting";
      const sig = String(decline) + String(awaiting);
      if (sig === footKey) return;
      footKey = sig;
      const buttons = [];
      if (decline) buttons.push(K.U.btn(t("pt.decline"), "tertiary", async (event) => {
        if (paused() || ended || cancelling || footKey !== sig) return;
        cancelling = true;
        event.currentTarget.disabled = true;
        try {
          const result = await K.API.exitProviders.pilot({ op: "cancel", job_id: key });
          if (result?.job?.state !== "cancelled") throw new Error();
          if (!ended) back();
        } catch (_) {
          if (!ended) { actions(null); ui.describe(t("pv.retry"), false); }
        } finally { cancelling = false; }
      }, { md: true }));
      buttons.push(K.U.btn(t("pt.return"), "primary", back, { md: true }));
      ui.dialog.setFoot(buttons);
    }
    actions(null);
    const leave = () => ui.dialog.close();
    let inFlight = false;
    async function refresh() {
      if (ended || inFlight || document.hidden) return;
      if (paused()) return leave();
      inFlight = true;
      try {
        const v = await K.API.exitProviders.view({ kind, job_id: key, after });
        if (ended || paused() || document.hidden) return;
        const next = v.frames?.[0];
        if (!v.active || v.has_frame === false) { ui.reset(); after = 0; }
        const order = kind === "pilot" && v.step === "order" ?
          v.accepted ? "pt.accepted" : v.confirmed || v.paid_risk ? "pt.approved" : "pt.verifyTotal" : null;
        const info = t(v.state === "awaiting" ? "pt.waitDecision" : states[v.state] || order || steps[v.step] || (v.active ? "pv.start" : "pv.end"));
        actions(v);
        ui.describe(info, !v.active);

        update(v, info);
        if (!v.active) {
          clearInterval(guard);
          ended = true;
          if (kind !== "pilot") ui.dialog.setFoot([K.U.btn(t("c.close"), "primary", leave, { md: true })]);
          return;
        }
        if (next?.image) { ui.display(next); after = next.seq; }
      } catch (_) {
        after = 0;
        ui.reset();
        update(null);
        actions(null);
        ui.stage.classList.remove("pt-noimage", "pt-ip");
        ui.stage.querySelectorAll(".pt-report").forEach((item) => { item.hidden = true; });
        ui.describe(t("pv.retry"), false);
      } finally {
        inFlight = false;
        if (!ended && !document.hidden) timer = setTimeout(refresh, after ? 350 : 300);
      }
    }
    function visibility() {
      clearTimeout(timer);
      ui.reset();
      after = 0;
      if (!document.hidden && !ended) refresh();
    }
    document.addEventListener("visibilitychange", visibility);
    guard = setInterval(() => { if (paused() || !ui.dialog.box.isConnected) leave(); }, 300);
    refresh();
  }
  window.KaskadPartnerViewer = Object.freeze({ shell, open, comment });
})(window.KaskadPanel);
