/* Kaskad NODE-WZ — хозяин окна «Добавить ноду выхода» (../pages/nodes.js, одно на панель и мастер) на странице мастера
   «Быстрый старт». Окно строится компонентами панели; app.js мастер не грузит, поэтому здесь — те из них, что окно
   зовёт (U.btn, chip, p, al, kv, code, field, input, select, radio, check, seg, list), слой окна (openDialog), el и
   icon. Разметка — та же, что у U панели (app.js, «8. Набор блоков U» и «9. Слои»), стили — components.css, который
   мастер уже грузит: окно в мастере выглядит как в панели, вид мастера не меняется. Новый вызов U в окне —
   сюда тоже (тест tests/setup/test_setup_nodes.py сверяет список). Режима стрима панели в мастере нет (o.sec не
   действует). Атрибутов style нет (CSP): ширина окна — свойством --dlg-w.

   window.KaskadNodeHost.kit({t, fmtDur, layer(on)}) -> {el, icon, isPhone, fmtDur, U, openDialog}
     t       — тексты мастера (c.close, c.copy, c.copied)
     layer   — окно открылось (true) / закрылось (false): мастер делает страницу под ним недоступной (inert) */
"use strict";

(() => {
  function append(n, kids) {
    for (const c of kids) {
      if (Array.isArray(c)) append(n, c);
      else if (c === null || c === undefined || c === false) continue;
      else n.append(c.nodeType ? c : document.createTextNode(String(c)));
    }
  }
  // как el панели: on<событие> — обработчик, value — после детей (select), true — пустой атрибут, null/false — нет атрибута
  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    let val;
    for (const k of Object.keys(attrs || {})) {
      const v = attrs[k];
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k === "value") val = v;
      else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    append(n, kids);
    if (val !== undefined) n.value = val;
    return n;
  }
  const txt = (s) => document.createTextNode(String(s));
  function icon(name, size, cls) {
    const w = el("span", { class: "gi" + (cls ? " " + cls : ""), "aria-hidden": "true" });
    const s = window.KaskadIcons ? window.KaskadIcons.svg(name, size || 16) : null;
    if (s) w.append(s);
    return w;
  }
  const isPhone = () => document.documentElement.dataset.device === "phone";
  async function copyText(s) {
    try { await navigator.clipboard.writeText(String(s)); return true; } catch (e) { /* без доступа к буферу — запасной путь */ }
    const a = el("textarea", { class: "qs-vh", "aria-hidden": "true", readonly: true });
    a.value = String(s);
    document.body.append(a);
    a.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    a.remove();
    return ok;
  }
  const AL_GLYPH = { success: "check", warning: "exclamation", danger: "xmark" };

  function kit(o) {
    const t = o.t;
    const layers = [];
    const U = {
      btn(label, kind, onClick, b = {}) {
        const KC = { primary: "ga-btn--primary", tertiary: "ga-btn--tertiary", ghost: "ga-btn--ghost", danger: "ga-btn--danger", dsoft: "ga-btn--danger-soft", inverse: "ga-btn--inverse", copy: "gx-copy", link: "gx-link" };
        const special = kind === "copy" || kind === "link";
        const cls = ["ga-btn", KC[kind] || KC.tertiary];
        if (!b.md && !special) cls.push("ga-btn--sm");
        if (b.icon && label && !special) cls.push("ga-btn--wi");
        if (b.icon && !label) cls.push("ga-btn--icon");
        if (b.cls) cls.push(b.cls);
        const n = el("button", { type: "button", class: cls.join(" "), "aria-label": b.aria || (label ? null : (b.tip || null)), title: b.tip || null, disabled: b.dis ? true : null });
        if (b.icon) n.append(icon(b.icon, special ? 14 : b.isz || 16));
        if (label) n.append(txt(label));
        if (onClick && !b.dis) n.addEventListener("click", (ev) => { ev.stopPropagation(); U.busyWhile(n, onClick(ev, n)); });
        return n;
      },
      busyWhile(b, r) {
        if (!r || typeof r.then !== "function" || b.classList.contains("gx-copy")) return r;
        const tm = setTimeout(() => { if (b.isConnected) b.setAttribute("aria-busy", "true"); }, 250);
        const done = () => { clearTimeout(tm); b.removeAttribute("aria-busy"); };
        r.then(done, done);
        return r;
      },
      chip(label, tone) {
        const tn = tone && tone !== "default" ? tone : "";
        return el("span", { class: "gx-chip" + (tn ? " gx-chip--" + tn : "") }, txt(label));
      },
      p(text, b = {}) {
        const n = el("p", { class: "gx-p" + (b.fg ? " gx-p--fg" : "") + (b.lg ? " gx-p--lg" : "") + (b.center ? " gx-p--center" : "") });
        if (text) n.append(txt(text));
        return n;
      },
      al(tone, title, text, b = {}) {
        const tn = tone === "success" || tone === "warning" || tone === "danger" ? tone : "plain";
        const n = el("div", { class: "gx-al gx-al--" + tn, role: b.role || (tn === "danger" ? "alert" : "status") });
        n.append(el("span", { class: "gx-al__icon" }, tn === "plain" ? icon(b.icon || "circle-info", 14) : icon(AL_GLYPH[tn], 14)));
        const body = el("div", { class: "gx-al__body" }), tx = el("span", { class: "gx-al__text" });
        if (title) tx.append(el("b", { text: title }), txt(" "));
        if (text) tx.append(txt(text));
        body.append(tx);
        if (b.code) body.append(el("code", { class: "gx-al__code", text: b.code }));
        const btns = (b.btns || []).filter(Boolean);
        if (btns.length) body.append(el("div", { class: "gx-al__btns" }, btns));
        n.append(body);
        return n;
      },
      kv(rows) {
        const n = el("div", { class: "gx-kv" });
        rows.filter(Boolean).forEach((r) => {
          const has = r.v !== undefined && r.v !== null && r.v !== "";
          const v = el("span", { class: "gx-kv__v" + (r.mono ? " gx-kv__v--mono" : "") + (r.mono && r.wrap ? " gx-kv__v--wrap" : "") });
          const tx = el("span", { class: "gx-kv__text", title: r.mono && has && !r.wrap ? String(r.v) : null });
          if (has) tx.append(txt(String(r.v)));
          if (r.s) tx.append(el("small", { text: r.s }));
          v.append(tx);
          const bs = (r.btns || []).filter(Boolean);
          if (bs.length) v.append(el("span", { class: "gx-kv__btns" }, bs));
          if (r.copy) v.append(U.copyIcon(r.copy));
          n.append(el("div", { class: "gx-kv__row" }, el("span", { class: "gx-kv__k", text: r.k }), v, el("span", { class: "gx-kv__end" })));
        });
        return n;
      },
      copyIcon(text) {
        const b = el("button", { type: "button", class: "gx-kv__copy", title: t("c.copy"), "aria-label": t("c.copy") }, icon("copy", 14));
        b.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          let value = "";
          try { value = typeof text === "function" ? await text() : text; } catch (e) { return; }
          if (!value || !(await copyText(value))) return;
          b.classList.add("is-done");
          b.replaceChildren(icon("check", 14));
          clearTimeout(b._t);
          b._t = setTimeout(() => { b.classList.remove("is-done"); b.replaceChildren(icon("copy", 14)); }, 1600);
        });
        return b;
      },
      copyBtn(text, label, opts = {}) {
        const base = label || t("c.copy");
        const b = U.btn(base, opts.kind || "copy", async () => {
          let value = "";
          try { value = typeof text === "function" ? await text() : text; } catch (e) { return; }
          if (!value || !(await copyText(value))) return;
          b.classList.add("is-done");
          b.replaceChildren(icon("check", 14), txt(t("c.copied")));
          clearTimeout(b._t);
          b._t = setTimeout(() => { b.classList.remove("is-done"); b.replaceChildren(icon("copy", 14), txt(base)); }, 1600);
        }, { icon: "copy" });
        return b;
      },
      code(text) {
        const b = U.copyBtn(text);
        return el("div", { class: "gx-code" }, el("div", { class: "gx-code__box" }, el("code", { class: "gx-code__text", text }), b));
      },
      field(label, input, b = {}) {
        const l = el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: label }));
        const btns = (b.btns || []).filter(Boolean);
        l.append(btns.length ? el("span", { class: "gx-field__row" }, input, btns) : input);
        if (b.hint !== undefined) l.append(el("span", { class: "gx-hint", text: b.hint || "" }));
        return l;
      },
      input(b = {}) {
        const tag = b.tag || "input";
        const i = el(tag, { class: "gx-input" + (b.mono ? " gx-input--mono" : "") + (b.num ? " gx-input--num" : ""),
          type: tag === "select" ? null : (b.type || "text"), placeholder: b.ph || null, inputmode: b.im || null, autocomplete: b.ac || "off",
          spellcheck: tag === "select" ? null : "false", maxlength: b.max ? b.max * 2 : null, disabled: b.dis ? true : null, "aria-label": b.aria || null });
        if (b.value !== undefined && b.value !== null) i.value = String(b.value);
        if (b.max) i.addEventListener("input", (ev) => { if (ev.isComposing) return; const a = Array.from(i.value); if (a.length > b.max) i.value = a.slice(0, b.max).join(""); });
        if (b.onInput) i.addEventListener("input", () => b.onInput(i.value, i));
        if (b.onEnter) i.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); b.onEnter(i.value, i); } });
        return i;
      },
      select(options, value, onChange, b = {}) {
        const s = U.input(Object.assign({}, b, { tag: "select" }));
        options.forEach((op) => s.append(el("option", { value: op.v, text: op.l })));
        if (value !== undefined && value !== null) s.value = String(value);
        if (onChange) s.addEventListener("change", () => onChange(s.value, s));
        return s;
      },
      radio(items, b = {}) {
        const n = el("div", { class: "gx-radio", role: "radiogroup", "aria-label": b.aria || null });
        items.filter(Boolean).forEach((it) => {
          const r = el("button", { type: "button", class: "gx-radio__i", role: "radio", "aria-checked": String(!!it.on), "aria-disabled": it.dis ? "true" : null },
            el("span", { class: "gx-radio__o" }),
            el("span", { class: "gx-radio__b" }, el("span", { class: "gx-radio__t" }, el("span", { text: it.title })),
              it.desc ? el("span", { class: "gx-radio__d", text: it.desc }) : null, it.note ? el("span", { class: "gx-radio__n", text: it.note }) : null));
          if (it.pick && !it.dis) r.addEventListener("click", () => it.pick());
          n.append(r);
        });
        return n;
      },
      check(items) {
        const n = el("div", { class: "gx-radio", role: "group" });
        items.filter(Boolean).forEach((it) => {
          const c = el("button", { type: "button", class: "gx-checkcard", role: "checkbox", "aria-checked": String(!!it.on), disabled: it.dis ? true : null },
            el("span", { class: "gx-box" }, icon("check", 14)),
            el("span", { class: "gx-radio__b" }, el("span", { class: "gx-radio__t" }, el("span", { text: it.title })), it.desc ? el("span", { class: "gx-radio__d", text: it.desc }) : null));
          if (it.pick && !it.dis) c.addEventListener("click", () => it.pick(!it.on, c));
          n.append(c);
        });
        return n;
      },
      seg(items, b = {}) {
        const s = el("div", { class: "gx-seg", role: "group", "aria-label": b.aria || b.label || null });
        items.filter(Boolean).forEach((it) => {
          const x = el("button", { type: "button", "aria-pressed": String(!!it.on), disabled: it.dis ? true : null }, txt(it.label));
          if (it.pick && !it.dis) x.addEventListener("click", () => it.pick());
          s.append(x);
        });
        const wrap = el("div", { class: "gx-segwrap" }, s);
        return b.label ? el("div", { class: "gx-seg-label" }, el("span", { text: b.label }), wrap) : wrap;
      },
      list(items) {
        const n = el("div", { class: "gx-list" });
        items.filter(Boolean).forEach((it) => {
          const row = el("div", { class: "gx-list__i" }, el("div", { class: "gx-list__b" },
            el("div", { class: "gx-list__t" }, el("span", { class: "gx-list__title", text: it.title })), el("div", { class: "gx-list__meta" }, it.meta || "")));
          const st = (it.chips || []).filter(Boolean);
          if (st.length) row.append(el("div", { class: "gx-list__st" }, st));
          n.append(row);
        });
        return n;
      },
      skel(n, b = {}) {
        const W6 = ["58%", "44%", "66%", "50%", "40%", "62%"];
        const box = el("div", { class: "gx-skel" + (b.card ? " gx-skel--cards" : ""), "aria-busy": "true", "aria-label": t("c.loading") });
        const phone = isPhone();
        const bars = phone ? [["36px", "36px", "var(--r-field)"], [null, "10px", "999px"]] : [["36px", "36px", "var(--r-field)"], [null, "10px", "999px"], ["70%", "10px", "999px"], ["88px", "20px", "999px"]];
        for (let i = 0; i < n; i += 1) {
          const r = el("div", { class: "gx-skel__r" });
          r.style.setProperty("--cols", phone ? "36px minmax(0,1fr)" : "36px minmax(0,2fr) minmax(0,1fr) 90px");
          bars.forEach(([w, h, rad]) => { const s = el("span", { class: "gx-sk" }); s.style.width = w || W6[i % 6]; s.style.height = h; s.style.borderRadius = rad; r.append(s); });
          box.append(r);
        }
        return box;
      },
    };

    // Окно — как openDialog панели (шапка со значком и крестиком, тело, низ с кнопками; на телефоне md — листом снизу).
    // Слой — свой узел в <body>: мастер перерисовывает #layers целиком на каждом кадре. Esc закрывает, Tab — внутри окна,
    // фокус после закрытия — на кнопку, что открыла
    function openDialog(d = {}) {
      const size = d.size || "sm";
      const opener = document.activeElement;
      const bd = el("div", { class: "gx-dlg-bd" + (isPhone() && size !== "sm" ? " gx-dlg-bd--sheet" : ""), "data-k": "node-win" });
      const box = el("div", { class: "gx-dlg", role: "dialog", "aria-modal": "true", "aria-label": d.title || null, tabindex: "-1" });
      box.style.setProperty("--dlg-w", { sm: "440px", md: "580px", lg: "900px" }[size] || size);
      const close = (result) => {
        if (!bd.isConnected) return;
        bd.remove();
        document.removeEventListener("keydown", keys, true);
        const i = layers.indexOf(bd);
        if (i >= 0) layers.splice(i, 1);
        if (o.layer) o.layer(layers.length > 0);
        try { if (opener && opener !== document.body && opener.isConnected) opener.focus(); } catch (e) { /* узла нет */ }
        if (d.onClose) d.onClose(result);
      };
      const head = el("div", { class: "gx-sheet__head gx-sheet__head--top" });
      if (d.icon) head.append(el("span", { class: "gx-sheet__ic" }, icon(d.icon, 20)));
      const tt = el("div", { class: "gx-sheet__tt" }, el("div", { class: "gx-card__titlerow" }, el("h2", { class: "gx-sheet__title", text: d.title || "" })));
      if (d.sub) tt.append(el("div", { class: "gx-sheet__sub", text: d.sub }));
      head.append(tt, el("button", { type: "button", class: "gx-close", "aria-label": t("c.close"), onclick: () => close(null) }, icon("xmark", 16)));
      const body = el("div", { class: "gx-dlg__body" });
      const foot = el("div", { class: "gx-dlg__foot" });
      const setFoot = (btns) => { foot.replaceChildren(...(btns || []).filter(Boolean)); foot.hidden = !foot.childNodes.length; };
      setFoot(d.foot);
      box.append(head, body, foot);
      bd.append(box);
      bd.addEventListener("mousedown", (ev) => { bd._down = ev.target === bd; });
      bd.addEventListener("click", (ev) => { if (ev.target === bd && bd._down) close(null); });
      const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";
      function keys(ev) {
        if (layers[layers.length - 1] !== bd) return;
        if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(null); return; }
        if (ev.key !== "Tab") return;
        const list = Array.from(box.querySelectorAll(FOCUSABLE)).filter((n) => n.offsetParent !== null || n === document.activeElement);
        if (!list.length) { ev.preventDefault(); return; }
        const first = list[0], last = list[list.length - 1], cur = document.activeElement;
        if (!box.contains(cur)) { ev.preventDefault(); (ev.shiftKey ? last : first).focus(); }
        else if (ev.shiftKey && (cur === first || cur === box)) { ev.preventDefault(); last.focus(); }
        else if (!ev.shiftKey && cur === last) { ev.preventDefault(); first.focus(); }
      }
      document.addEventListener("keydown", keys, true);
      document.body.append(bd);
      layers.push(bd);
      if (o.layer) o.layer(true);
      setTimeout(() => {
        if (!bd.isConnected || box.contains(document.activeElement)) return;
        const f = box.querySelector("input:not([type=hidden]), textarea, select") || box.querySelector(".gx-dlg__foot .ga-btn--primary, .gx-dlg__foot .ga-btn");
        if (f && !isPhone()) f.focus(); else box.focus({ preventScroll: true });
      }, 30);
      return { el: bd, box, body, foot, close, setFoot };
    }
    return { el, icon, isPhone, fmtDur: o.fmtDur, U, openDialog };
  }

  window.KaskadNodeHost = { kit };
})();
