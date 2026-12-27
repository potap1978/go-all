"use strict";
(() => {
  const $ = selector => document.querySelector(selector);
  const startChat = new URLSearchParams(location.search).get("view")==="ai";
  const params = new URLSearchParams(location.hash.slice(1));
  let signed = params.get("tgWebAppData") || "";
  history.replaceState({k3:["panel"]}, "", location.pathname);
  params.delete("tgWebAppData");
  let panel = $("#admin"), panelDeadline, panelStarted = false;
  const appleMobile = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const panelBase = new URL("./panel/", location.href);
  let initialLook, expireTimer, expires = 0;
  const lightSystem = matchMedia("(prefers-color-scheme: light)");
  lightSystem.addEventListener?.("change",()=>{
    // A direct AI launch has no panel frame listening for theme changes yet.
    if (initialLook?.theme === "system") applyTheme(lightSystem.matches ? "light" : "dark");
  });
  function applyTheme(theme, look) {
    if (look) initialLook = {...look};
    document.body.classList.toggle("k3-light", theme === "light");
  }
  // A direct same-origin call from this frame only. Never send credentials
  // through postMessage, even to Telegram Web or another same-origin frame.
  window.attachK3Panel = child => {
    const base = panelBase;
    if (!session || child !== panel.contentWindow || child.location.origin !== base.origin ||
        child.location.pathname !== base.pathname) throw Error();
    return Object.freeze({
      look: initialLook,
      onTheme: applyTheme,
      onLanguage(code) {
        if (child !== panel.contentWindow) return;
        setLanguage(code);
        clearTimeout(panelDeadline);
        $("#gate").hidden = true;
        syncPending();
      },
      reloadPanel: !appleMobile ? null : code => {
        if (child === panel.contentWindow && session) restartPanel(code, child.location.hash);
      },
      openChat() { if (session) tab("chat"); },
      end() { if (child === panel.contentWindow) end(); },
      async request(url, init = {}) {
        if (child !== panel.contentWindow) throw Error("K3");
        const dest = new URL(url);
        if (!session || Date.now() >= expires) { end(); throw Error(connect); }
        if (dest.origin !== base.origin || !dest.pathname.startsWith(base.pathname + "api/") ||
            dest.username || dest.password || dest.hash) throw Error("K3");
        const headers = new Headers(init.headers);
        headers.set("X-K3-Session", session);
        headers.set("X-Kaskad-Admin", "1");
        // WebKit sends Origin: null on writes with no-referrer. Send just
        // the origin to this same-origin API, never a path or launch data.
        let ac = null, timer = null;
        if (!init.signal && typeof AbortController === "function") {
          ac = new AbortController();
          timer = setTimeout(() => ac.abort(), 30000);
        }
        let result;
        try {
          result = await fetch(dest.href, {...init, headers, mode:"same-origin",
            credentials:"omit", redirect:"error", cache:"no-store", referrerPolicy:"strict-origin",
            signal: init.signal || (ac ? ac.signal : undefined)});
        } finally {
          if (timer) clearTimeout(timer);
        }
        if (result.status === 401 && child === panel.contentWindow) end();
        return result;
      }
    });
  };
  let initialLang = navigator.language.toLowerCase().startsWith("ru") ? "ru" : "en";
  try {
    const tgLang = JSON.parse(new URLSearchParams(signed).get("user"))?.language_code;
    if (tgLang) initialLang = tgLang.startsWith("ru") ? "ru" : "en";
  } catch (_) {}
  let lang, connect, failed, modes, status, pages, phases, stageNames;
  let micLabel, micStop, micBusy, review, micErrors;
  const t = (ru, en) => lang === "ru" ? ru : en;
  const messages = $("#messages"), field = $("#text"), hint = $("#hint"), mic = $("#mic"), events = $("#events");
  const element = (tag, text = "", cls = "") => {
    const el = document.createElement(tag);
    el.textContent = text;
    el.className = cls;
    return el;
  };
  const button = (text, fn, cls) => {
    const b = element("button", text, cls);
    b.type = "button";
    b.onclick = fn;
    return b;
  };
  let session = "", busy = false, voice = false, recorder, voiceCaps, pollTimer, polling = false;
  let key = "", active = "";
  const thread = $("#thread");
  // Localize only our controls. Replies, confirmation text and user input
  // keep their original contents, even if they happen to match a UI label.
  const chatLabels = new WeakMap();
  function chatButton(title,fn,cls) {
    const b = button(title(),fn,cls);
    chatLabels.set(b,title);
    return b;
  }
  let followChat = true, noticeTimer;
  let selectedMode;
  const mode = name=>{
    selectedMode=name;
    const title=modes[name] || "K3";
    label($("#mode"),title).replaceChildren(icon("shield"),element("span",title),icon("down"));
  };
  function notice(text) {
    const msg=$("#notice");
    msg.hidden=false;
    msg.textContent=text;
    clearTimeout(noticeTimer);
    noticeTimer=setTimeout(()=>{msg.hidden=true;},4400);
  }
  function bottom() {messages.scrollTop=messages.scrollHeight;}
  messages.onscroll=()=>{followChat=messages.scrollHeight-messages.clientHeight-messages.scrollTop<50;};
  function explanations(lines, open=false) {
    if (!Array.isArray(lines) || !lines.length) return null;
    const block = element("details","","explanations");
    block.open = open;
    block.append(element("summary",t("Пояснения модели","Model explanations")));
    for (const text of lines) block.append(element("p",text));
    return block;
  }
  const say = (text,cls,briefs)=>{
    thread.querySelector(".welcome")?.remove();
    const article = element("article",text,cls);
    if (!cls && /(\*\*|\x60)/.test(text)) {
      article.replaceChildren();
      text.split(/(\*\*[^*\n]{1,240}\*\*|\x60[^\x60\n]{1,240}\x60)/g).forEach((s,i)=>{
        if (!(i%2)) article.append(document.createTextNode(s));
        else article.append(s.startsWith("**") ? element("strong",s.slice(2,-2)) : element("code",s.slice(1,-1)));
      });
    }
    const notes = explanations(briefs);
    if (notes) article.prepend(notes);
    thread.append(article);
    if(cls==="me") followChat=true;
    if(followChat) bottom();
  };
  function setBusy(next, info = "") {
    busy = next;
    hint.textContent = info;
    // Leave the composer focused and editable for the next draft. send() guards the pending turn.
    $("#send").disabled = busy || !!recorder || !field.value.trim();
    $("#more").disabled = $("#mode").disabled = busy || !!recorder;
    if (busy || recorder) hidePopup();
    mic.disabled = busy;
  }
  function stopAudio(cancel) {
    // Navigation stops capture immediately but preserves text already visible in the field.
    if (cancel) recorder?.cancel();
    else recorder?.stop();
  }
  function end() {
    stopAudio(true);
    clearTimeout(pollTimer);
    session = "";
    setBackButton(false);
    clearTimeout(expireTimer);
    clearTimeout(panelDeadline);
    panel.remove();
    $("#gate").classList.remove("loading-panel");
    hidePopup();
    $("#workspace").hidden=true;
    document.body.classList.remove("in-chat");
    $("#gate").hidden=false;
    $("#gate").replaceChildren(icon("logo"),element("h1","K3"),element("p",connect));
    field.value="";
    lastDoc=null;
    [thread,$("#runs"),$("#journal"),$("#screen")].forEach(el=>el.replaceChildren());
  }
  async function api(action, data = {}, signal) {
    const audio = data instanceof Blob;
    const ms = (action === "progress" || action === "terminal" || action === "activity" || action === "logout") ? 15000 : 120000;
    let ac = null, timer = null, onAbort = null;
    let effSignal = signal;
    if (typeof AbortController === "function") {
      ac = new AbortController();
      timer = setTimeout(() => ac.abort(), ms);
      if (signal) {
        if (signal.aborted) ac.abort();
        else { onAbort = () => ac.abort(); signal.addEventListener("abort", onAbort, { once: true }); }
      }
      effSignal = ac.signal;
    }
    let res;
    try {
      res = await fetch("./api", {method:"POST", credentials:"omit", cache:"no-store", redirect:"error", signal: effSignal,
        headers:{"Content-Type":audio ? data.type : "application/json","X-Kaskad-Admin":"1",
                 "X-K3-Action":action,"X-K3-Session":session,"X-K3-Lang":lang},
        body:audio ? data : JSON.stringify(data)});
      if (res.status === 401) { end(); throw Error(connect); }
      const obj = await res.json();
      if (!res.ok) throw Object.assign(Error(obj.error || failed), {status:res.status});
      return obj;
    } finally {
      if (timer) clearTimeout(timer);
      if (signal && onAbort) signal.removeEventListener("abort", onAbort);
    }
  }
  const paths = {
    account:"M20 21v-2a5 5 0 0 0-5-5H9a5 5 0 0 0-5 5v2M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
    ai:"M10 3c0 6-2 9-8 9 6 0 8 3 8 9 0-6 2-9 8-9-6 0-8-3-8-9Zm9-1v6m-3-3h6m-3 11v5m-2.5-2.5h5",
    panel:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    terminal:"M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM6 9l3 3-3 3m6 0h5",
    activity:"M3 12a9 9 0 1 0 2.6-6.4L3 8m0-5v5h5m4-1v5l3 2",
    down:"M6 9l6 6 6-6", right:"m9 6 6 6-6 6",back:"M20 12H4m7-7-7 7 7 7",
    reload:"M20 10a8 8 0 1 0-.3 5M20 4v6h-6",plus:"M5 12h14M12 5v14",
    send:"M4 12h16m-7-7 7 7-7 7",mic:"M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0ZM5 11a7 7 0 0 0 14 0M12 18v4",
    shield:"M12 2 4 5v6q0 7 8 11 8-4 8-11V5ZM9 12l2 2 4-4",
    users:"M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2m6.5-18a4 4 0 1 0 .01 8 4 4 0 1 0-.01-8M16 4a4 4 0 0 1 0 7m2 4q4 1 4 6",
    globe:"M2 12a10 10 0 1 0 20 0 10 10 0 0 0-20 0M2 12h20M12 2q-8 10 0 20 8-10 0-20",
    server:"M3 3h18v7H3zM3 14h18v7H3zM7 6.5h.5M7 17.5h.5",
    arrow:"M3 7h18l-4-4m4 14H3l4 4",list:"M8 6h13M8 12h13M8 18h13M3 6h.5M3 12h.5M3 18h.5",
    pulse:"M2 12h5l3-8 4 16 3-8h5", monitor:"M2 4h20v13H2zM8 21h8m-4 0v-4M6 11h3l2-4 2 7 2-3h3",
    route:"M6 8a3 3 0 1 1 .01 0M18 22a3 3 0 1 1 .01 0M6 8v1q0 3 3 3h6q3 0 3-3V4m-3 3 3-3 3 3M6 14v6",
    link:"m10 13 4-4M9 7l3-3a5 5 0 0 1 7 7l-3 3M15 17l-3 3a5 5 0 0 1-7-7l3-3",
    cloud:"M6 18a4 4 0 1 1 0-8 6 6 0 0 1 12 0 4 4 0 1 1 0 8Z",
    cpu:"M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3",
    logout:"M10 21H4V3h6m-1 9h12m-5-5 5 5-5 5",stop:"M6 6h12v12H6z",check:"m4 12 5 5L20 6",
    trash:"M3 6h18M6 6l1 15h10l1-15M9 6V3h6v3m-5 4v7m4-7v7",file:"M6 2h8l5 5v15H6zM14 2v6h5m-9 6h5m-5 4h5",
    chat:"M3 4h18v13H9l-6 4z",close:"M5 5l14 14M5 19 19 5"
  };
  function icon(name) {
    const make = tag => document.createElementNS("http://www.w3.org/2000/svg",tag);
    const svg = make("svg"), child = make(paths[name] ? "path" : "use");
    svg.setAttribute("aria-hidden","true");
    svg.setAttribute("viewBox","0 0 24 24");
    if (paths[name]) child.setAttribute("d",paths[name]);
    else child.setAttribute("href","#"+name);
    svg.append(child);
    return svg;
  }
  function label(b, value) { b.title = value; b.setAttribute("aria-label",value); return b; }
  function action(name, title, fn, cls = "") {
    const b = label(button("",fn,cls),title);
    b.append(icon(name));
    return b;
  }
  let current = "panel", opener, infoKey = "", shown = "", lastDoc;
  const popup = $("#popup");
  function hidePopup() {
    popup.hidden = true;
    opener?.setAttribute("aria-expanded","false");
    popup.replaceChildren();
    opener = null;
  }
  function pop(b, items, cls="") {
    const was = opener;
    hidePopup();
    if (was === b) return;
    opener = b;
    b.setAttribute("aria-expanded","true");
    popup.className = cls;
    popup.replaceChildren(...items);
    popup.hidden = false;
    if (b.matches(":focus-visible")) popup.querySelector("button:enabled")?.focus();
  }
  function option(name,title,fn) {
    const b = action(name,title,()=>{hidePopup();fn();});
    b.append(element("span",title));
    return b;
  }
  document.addEventListener("pointerdown",e=>{
    if (!popup.hidden && !popup.contains(e.target) && !opener.contains(e.target)) hidePopup();
  });
  document.addEventListener("focusin",e=>{
    if (opener && e.target !== opener && !popup.contains(e.target)) hidePopup();
  });
  function dismissPopup() {
    opener?.focus();
    hidePopup();
  }
  document.addEventListener("keydown",e=>{if (e.key === "Escape" && opener) dismissPopup();});

  // The browser shares navigation history across frames. Give the visible
  // views entries of their own. Reuse an earlier tab on the current path,
  // so switching repeatedly cannot evict the panel entry. Store only tab IDs.
  function tab(page) {
    if (!session || Date.now() >= expires) return end();
    if (page !== current) {
      const path = history.state.k3;
      const backTo = path.indexOf(page);
      if (backTo >= 0) return history.go(backTo - path.length + 1);
      history.pushState({k3:[...path,page]}, "");
    }
    showPage(page);
  }
  window.addEventListener("popstate", e=>{
    const page = e.state?.k3?.at(-1);
    if (session && Object.hasOwn(pages,page)) showPage(page);
  });
  function restartPanel(code = lang, hash = "") {
    const fresh = panel.cloneNode(false);
    fresh.removeAttribute("src");
    panel.replaceWith(fresh);
    panel = fresh;
    panel.addEventListener("load",syncPending);
    startPanel(code, hash);
  }

  function startPanel(code = lang, hash = "") {
    if (!session || Date.now() >= expires) return end();
    panelStarted = true;
    const frame = panel, gate = $("#gate");
    gate.classList.add("loading-panel");
    gate.hidden = false;
    gate.replaceChildren(...loading.cloneNode(true).childNodes);
    const fail = () => {
      if (frame !== panel || !session) return;
      clearTimeout(panelDeadline);
      gate.replaceChildren(icon("logo"),element("p",t("Не удалось загрузить панель.","Could not load the panel.")),
        button(t("Повторить","Retry"),()=>restartPanel(code,hash),"primary"));
    };
    clearTimeout(panelDeadline);
    panelDeadline = setTimeout(fail, 25000);
    const dest = new URL(panelBase);
    dest.hash = hash;
    if (!appleMobile) {
      frame.src = dest.href;
      return;
    }
    // Telegram iOS can cancel a subframe navigation after the HTTP 200.
    // Populate the initial, same-origin document with the inert K3 template.
    // Keep the ordinary panel URL and the same bridge checks as a network load.
    try {
      const tpl = $("#panelTemplate"), win = frame.contentWindow, doc = frame.contentDocument;
      const shell = tpl.content.firstElementChild;
      doc.open();
      win.history.replaceState(null, "", dest.href);
      // The initial empty document is in quirks mode on iOS. Only this
      // constant doctype goes through its parser. Content uses DOM nodes.
      doc.write("<!doctype html>");
      doc.close();
      const root = doc.documentElement;
      for (const attr of shell.attributes) root.setAttribute(attr.name, attr.value);
      root.lang = code;
      doc.body.replaceChildren(...doc.importNode(shell,true).childNodes);
      const asset = name => panelBase.href + name + "?v=" + encodeURIComponent(tpl.dataset.version);
      const css = doc.createElement("link");
      css.rel = "stylesheet";
      css.href = asset("k3.css");
      // Do not start the UI with a missing stylesheet or Telegram bridge.
      const scripts = ["telegram-panel.js", "boot.js", "k3.js"];
      const next = () => {
        if (frame !== panel || !session || !scripts.length) return;
        const name = scripts.shift();
        const script = doc.createElement("script");
        script.async = false;
        script.src = asset(name);
        script.onerror = fail;
        script.onload = next;
        doc.head.append(script);
      };
      css.onerror = fail;
      css.onload = next;
      doc.head.append(css);
    } catch (_) { fail(); }
  }
  function showPage(page) {
    if (!session || Date.now() >= expires) return end();
    if (recorder && page !== "chat") stopAudio(true);
    hidePopup();
    current = page;
    setBackButton(page !== "panel");
    document.body.classList.toggle("in-chat", page === "chat");
    for (const [id,[section]] of Object.entries(pages)) {
      $("#"+id).setAttribute("aria-pressed",String(id===page));
      $("#"+section).hidden = id!==page;
    }
    $("#workspace").hidden = page === "panel";
    if (page === "panel") {
      if (!panelStarted) startPanel();
      else panel.contentWindow?.dispatchEvent(new Event("resize"));
      return;
    }
    if (page === "terminal") {
      sshLoaded = false;
      active = "";
      $("#runs").hidden = true;
    }
    if (lastDoc && page === "chat") draw(lastDoc);
    poll();
    if (page === "chat") {
      if (!thread.childElementCount && !busy) welcome();
      if (followChat) bottom();
    }
  }
  $("#switcher").replaceChildren(icon("chat"),$("#title"),icon("down"));
  $("#home").prepend(icon("back"));
  $("#account").append(icon("account"));
  $("#home").onclick = ()=>tab("panel");
  $("#switcher").onclick = ev=>pop(ev.currentTarget,Object.entries(pages).map(([id,[,glyph,title]])=>option(glyph,title,()=>tab(id))));
  $("#account").onclick = ev=>pop(ev.currentTarget,[
    element("p",t("Администратор K3","K3 administrator")+" · Telegram"),
    option("activity",t("Журнал и разрешения","Activity and permissions"),()=>tab("activity")),
    option("logout",t("Выйти из K3","Sign out of K3"),()=>{api("logout").catch(()=>{});end();})
  ],"right");

  // The panel reloads on a language change. Relabel the persistent chat in
  // place so an open conversation, draft and pending decisions survive it.
  function setLanguage(next) {
    if ((next !== "ru" && next !== "en") || next === lang) return;
    document.documentElement.lang = lang = next;
    connect = t("Откройте мини-приложение заново через /web в личном чате с ботом K3.", "Reopen the Mini App using /web in your private K3 bot chat.");
    failed = t("Нет ответа. Проверьте журнал перед повтором.", "No response. Check activity before retrying.");
    modes = {helper:t("Помощник","Helper"), operator:t("Оператор","Operator"), autopilot:t("Автопилот","Autopilot")};
    status = {ok:t("Готово","Done"),error:t("Ошибка","Error"),pending:t("Ожидание","Pending"),stopped:t("Остановлено","Stopped"),start:t("Начато","Started")};
    pages = {
      panel: ["admin","panel",t("Панель","Panel")],
      chat: ["conversation","spark",t("Чат ИИ","AI chat")],
      terminal: ["console","terminal",t("Терминал","Terminal")],
      activity: ["events","activity",t("Журнал","Activity")]
    };
    phases = {
      model:t("Модель работает","Working"),tool:t("Выполняю шаг","Running a step"),
      checking:t("Диагностика SSH","SSH diagnostics"),analyzing:t("Анализирую данные","Analyzing results"),
      summary:t("Готовлю ответ","Preparing answer"),stopping:t("Остановка…","Stopping…")
    };
    stageNames = {
      inspect:t("Диагностика сервера","Server diagnostics"),
      targets:t("Подключённые серверы","Connected servers"),
      rotate_journal:t("Архивация журнала","Rotate journal"),
      package_info:t("Проверка пакета","Check package"),
      install_package:t("Установка пакета","Install package"),
      check_ip:t("Доступность IP","IP availability"),
      replace_ip:t("Замена IPv4","Replace IPv4")
    };
    micLabel = t("Голосовой ввод","Voice input");
    micStop = t("Остановить диктовку и проверить текст","Stop dictation and review text");
    micBusy = t("Распознаю речь…","Transcribing…");
    review = t("Проверьте текст и нажмите отправить.","Review and send your message.");
    micErrors = {
      denied:t("Доступ к микрофону запрещён.","Microphone access was denied."),
      unsupported:t("Диктовка недоступна. Можно отправить голосовое боту.","Dictation unavailable. Send voice directly to the bot."),
      empty:t("Не слышно речи. Проверьте микрофон.","No speech detected. Check the microphone."),
      limit:t("Дневной лимит ИИ исчерпан.","Daily AI limit reached."),
      network:t("Нет связи. Проверьте текст перед отправкой.","Connection lost. Check your draft before sending."),
      full:t("Сократите черновик. Следующая фраза не помещается.","Shorten your draft. The next phrase does not fit.")
    };
    for (const [id,[,glyph,title]] of Object.entries(pages)) {
      const b = label($("#"+id),title);
      b.replaceChildren(icon(id==="chat"?"ai":glyph),element("span",id==="chat"?t("ИИ","AI"):title));
      b.onclick = ()=>tab(id);
    }
    $("#title").textContent = pages.chat[2];
    $("#role").textContent = t("Администратор","Administrator");
    label($("#account"), $("#role").textContent);
    label($("#home"),t("В панель K3","Back to K3"));
    label($("#more"),t("Действия","Actions"));
    label($("#send"),t("Отправить","Send"));
    label(mic,micLabel);
    sshSelect.setAttribute("aria-label",t("Сервер для проверки","Server to check"));
    field.placeholder=t("Задайте вопрос или дайте поручение…","Ask a question or give a task…");
    field.setAttribute("aria-label",field.placeholder);
    if (selectedMode) mode(selectedMode);
    if (!busy && !recorder) hint.replaceChildren();
    thread.querySelector(".welcome")?.remove();
    for (const summary of thread.querySelectorAll(".explanations summary"))
      summary.textContent=t("Пояснения модели","Model explanations");
    for (const b of thread.querySelectorAll(".actions button")) {
      const title = chatLabels.get(b);
      if (title) b.textContent=title();
    }
    for (const phrase of thread.querySelectorAll(".decision textarea"))
      phrase.placeholder=t("Введите фразу выше","Type the phrase above");
    infoKey = shown = key = active = "";
    sshLoaded = false;
    lastDoc = null;
  }

  function entry(glyph, title, fn, note="") {
    const b = action(glyph,title,fn,"entry");
    b.append(element("span",title));
    if (note) b.append(element("small",note));
    b.append(icon("right"));
    return b;
  }
  function heading(name) {
    const div = element("div","","heading");
    div.append(element("h1",name));
    return div;
  }
  function countryLabels(item) {
    return (item.countries || []).filter(cc=>/^[A-Z]{2}$/.test(cc)).map(cc=>
      String.fromCodePoint(...[...cc].map(c=>0x1f1e6+c.charCodeAt(0)-65))+" "+cc);
  }
  // Only the pending state crosses into the panel, never a decision or phrase.
  function syncPending() {
    const pending = !!thread.querySelector(".decision");
    $("#chat").classList.toggle("waiting",pending);
    const trigger = panel.contentDocument?.getElementById("aiToggleBtn");
    if (!trigger) return;
    trigger.classList.toggle("w2-ai-trig--pending",pending);
    if (pending) {
      if (!trigger.dataset.originalTitle) trigger.dataset.originalTitle = trigger.title;
      label(trigger,t("ИИ K3 · Требуется подтверждение","K3 AI · Awaiting approval"));
    } else if (trigger.dataset.originalTitle) {
      label(trigger,trigger.dataset.originalTitle);
      delete trigger.dataset.originalTitle;
    }
  }
  panel.addEventListener("load",syncPending);
  function card(c) {
    const area = element("div", "", "actions decision");
    say([c.summary,c.block,c.phrase].filter(Boolean).join("\n"));
    let phrase;
    if (c.phrase) {
      phrase = element("textarea");
      phrase.autocomplete = "off";
      phrase.placeholder = t("Введите фразу выше", "Type the phrase above");
      area.append(phrase);
    }
    async function resolve(approve, remember = false) {
      if (busy || recorder || (approve && phrase && phrase.value !== c.phrase)) return;
      if (remember && !confirm(t("Повторять это действие на том же сервере до отзыва разрешения?","Allow this action on the same server until revoked?") + "\n" + c.summary)) return;
      area.remove();
      syncPending();
      await request("confirm",{id:c.cid, approve, remember, phrase:phrase?.value || ""});
    }
    area.append(chatButton(()=>c.once ? t("Разрешить раз","Allow once") : t("Подтвердить","Approve"), () => resolve(true), "primary"),
                chatButton(()=>t("Отмена","Cancel"), () => resolve(false)));
    if (c.can_remember) area.append(chatButton(()=>t("Разрешать всегда","Always allow"), () => resolve(true,true)));
    if (phrase) {
      const allow = [...area.querySelectorAll("button")].filter((_,i)=>i!==1);
      phrase.oninput=()=>allow.forEach(b=>{b.disabled=phrase.value!==c.phrase;});
      phrase.oninput();
    }
    thread.append(area);
    syncPending();
    if (followChat) bottom();
  }
  let progress = null;
  async function request(action,data,watch=false) {
    if (busy || recorder || !session) return;
    thread.querySelector(".welcome")?.remove();
    setBusy(true);
    const start=Date.now(), elapsed=element("span","0:00");
    const status=element("span",phases.model);
    elapsed.setAttribute("role","timer");
    status.setAttribute("role","status");
    const terminal=option("terminal",t("Открыть терминал","Open terminal"),()=>tab("terminal"));
    terminal.replaceChildren(icon("terminal"),status,elapsed);
    terminal.className="running";
    hint.replaceChildren(terminal);
    let ticker;
    const tick=()=>{
      if (!session || !elapsed.isConnected) return;
      const seconds=Math.floor((Date.now()-start)/1000);
      elapsed.textContent=Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0");
      ticker=setTimeout(tick,1000);
    };
    tick();
    tab(watch?"terminal":"chat");
    if (action === "chat" && window.crypto?.getRandomValues) {
      const ref = Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,"0")).join("");
      const stage = element("div","","chat-progress");
      stage.hidden = true;
      stage.setAttribute("role","status");
      thread.querySelector(".welcome")?.remove();
      thread.append(stage);
      progress = {ref,stage,status,previous:""};
      data = {...data,watch:ref};
    }
    poll();
    try {
      const result = await api(action,data);
      if (!session) return;
      progress?.stage.remove();
      progress = null;
      if (result.mode) mode(result.mode);
      if (result.ssh_targets) {
        say(t("Выберите сервер для диагностики.","Choose a server to check."));
        const choices = element("div","","actions");
        for (const n of result.ssh_targets) {
          const label = [...countryLabels(n),...(n.id==="k3"?["K3"]:[...n.products,n.id])].join(" · ");
          choices.append(button(label,()=>{ if (!busy && !recorder) request("chat",{text:"/ssh "+n.id}); }));
        }
        thread.append(choices);
        if (followChat) bottom();
      } else if (result.reply || result.error) say(result.reply || result.error, result.ok ? "" : "error",result.briefs);
      else if (action==="chat" && !result.confirm_card) say(failed,"error");
      if (result.ssh_target && result.ssh_target !== "k3") {
        const choices = element("div","","actions");
        const command = action => { if (!busy && !recorder) request("chat",{text:"/ssh "+result.ssh_target+" "+action}); };
        choices.append(chatButton(()=>t("Проверить IP","Check IP"),()=>command("check_ip")));
        if (result.can_replace_ip) choices.append(chatButton(()=>t("Заменить IPv4","Replace IPv4"),()=>command("replace_ip")));
        thread.append(choices);
        if (followChat) bottom();
      }
      for (const swap of result.swap_offers || [result.swap_offer]) {
        if (!swap || !/^(k3|n-[0-9a-f]{8})$/.test(swap.target) || !Number.isSafeInteger(swap.size_gib)
            || swap.size_gib<2 || !(swap.size_gib<=swap.max_gib)) continue;
        const choices = element("div","","actions");
        choices.append(chatButton(()=>t("Настроить swap","Set up swap")+" · "+swap.size_gib+" "+t("ГиБ","GiB")+" · "+swap.target,
          ()=>request("chat",{text:"/ssh "+swap.target+" swap "+swap.size_gib})));
        thread.append(choices);
        if (followChat) bottom();
      }
      if (result.confirm_card) card(result.confirm_card);
      if (!result.ok && current!=="chat") notice(t("Подробности ошибки в чате ИИ.","See AI chat for error details."));
    } catch (_) {
      if (session) {
        say(failed,"error");
        if (current!=="chat") notice(failed);
      }
    }
    finally {
      clearTimeout(ticker);
      progress?.stage.remove();
      progress = null;
      if (session) { setBusy(false); poll(); }
    }
  }
  function send() {
    const text = field.value.trim();
    if (!session || !text || busy || recorder) return;
    const data = {text,voice};
    say(text,"me");
    field.value = ""; field.rows=1;
    voice = false;
    request("chat", data);
  }
  const control = async (action,id) => {
    try {
      const result = await api(action,{id});
      if (!result.ok) throw Error();
      poll();
    } catch (_) { if (session) notice(failed); }
  };
  const row = (title, action) => {
    const div = element("div","","row");
    div.append(element("span",title), action);
    return div;
  };
  const clock = seconds=>new Date(seconds*1000).toLocaleTimeString(lang,{hour12:false});
  const channel = name=>({telegram:"Telegram",web:t("Панель","Web"),collector:t("Мониторинг","Monitor")})[name] || "K3";
  let sshLoaded = false;
  const sshSelect = element("select");
  function diagnostic(id="k3") {
    if (!busy && !recorder && /^(k3|n-[0-9a-f]{8})$/.test(id)) request("chat",{text:"/ssh "+id},true);
  }
  function renderTerminal(doc) {
    if (current !== "terminal" || !doc.terminal) return;
    const sessions = doc.terminal.filter(r=>/^(k3|n-[0-9a-f]{8})$/.test(r.target));
    const active = sessions.some(r=>!r.finished), tail = sessions.at(-1);
    if (!sshLoaded && Array.isArray(doc.ssh_targets)) {
      const selected = sshSelect.value || tail?.target;
      const options = doc.ssh_targets.filter(n=>/^(k3|n-[0-9a-f]{8})$/.test(n.id)).map(n=>{
        const name = n.id==="k3" ? [...countryLabels(n),t("K3 · Локально","K3 · Local")].join(" · ") : [...countryLabels(n),n.id,
          ...n.products.map(p=>p==="goamnezia"?"goAmnezia":"goVLESS")].join(" · ");
        return new Option(name,n.id);
      });
      sshSelect.replaceChildren(...options);
      if (options.some(o=>o.value===selected)) sshSelect.value=selected;
      sshLoaded = true;
      shown = "";
    }
    const next = JSON.stringify([sessions,busy,!!recorder,sshLoaded]);
    if (next === shown) return;
    shown = next;
    const screen = $("#screen"), bar = $("#terminal-bar"), foot = $("#terminal-foot");
    const pos = screen.scrollTop, follow = screen.scrollHeight - screen.clientHeight - pos < 42;
    const summary = active ? t("В работе","Running") : tail ? status[tail.state] : t("SSH · Нет активных операций","SSH · No active operations");
    const stamp = element("span",summary,active ? "good" : tail?.state || "");
    bar.replaceChildren(element("i","","dot "+stamp.className),stamp);
    if (tail) bar.append(element("small",channel(tail.channel)+" · "+clock(tail.start)));
    bar.append(action("down",t("В конец","Jump to end"),()=>{screen.scrollTop=screen.scrollHeight;}));
    const out = document.createDocumentFragment();
    const line = (text,cls="")=>out.appendChild(element("div",text,cls));
    if (!tail) {
      line(t("Здесь видны действия ИИ и их результаты. К3 проверяется локально, ноды — через агента по SSH. Выберите сервер или дайте задачу в чате.","Follow AI actions and results here. K3 runs checks locally and reaches node agents over SSH. Select a server or give the AI a task in chat."),"comment");
    }
    for (const run of sessions) {
      line(run.target==="k3" ? t("K3 · Локально","K3 · Local") : "SSH · "+run.target,"comment");
      for (const item of run.lines) {
        const {kind,text,target} = item;
        if (kind === "command") line(target+" $ "+text,"prompt");
        else if (kind === "action" && target==="k3") {
          const [op,...rest] = text.split(" ");
          line(target+" › "+[stageNames[op]||op,...rest].join(" "),"prompt");
        }
        else if (kind === "ssh") line("$ ssh kaskad@"+target+" "+text,"prompt");
        else if (kind === "exit") line("exit "+text,text==="0"?"good":"bad");
        else if (kind === "output") {
          for (const s of text.split("\n")) line(s,/\sactive$/.test(s)?"service":/\sfailed$/.test(s)?"bad":"");
        } else if(kind==="stdout" || kind==="error") line(text,kind);
      }
      if (run.finished) line((status[run.state]||run.state)+" · "+clock(run.finished),"complete "+run.state);
    }
    if (active) out.append(element("span","","cursor"));
    screen.replaceChildren(out);
    screen.scrollTop = follow ? screen.scrollHeight : pos;
    const test = option("pulse",t("Проверить","Run check"),()=>diagnostic(sshSelect.value));
    test.disabled = !sshSelect.value || active || busy || !!recorder;
    sshSelect.disabled = active || busy;
    foot.replaceChildren(sshSelect,test);
  }
  function renderJournal(doc) {
    if (events.hidden) return;
    const next = JSON.stringify([doc.events.at(-1)?.id,doc.grants]);
    if (next===key) return;
    key = next;
    const journal = $("#journal");
    const expanded = new Set([...journal.querySelectorAll("details[open]")].map(e=>e.dataset.id));
    const sections = [heading(pages.activity[2])];
    const permissions = element("details");
    permissions.dataset.id="permissions";
    permissions.open = expanded.has("permissions");
    permissions.append(element("summary",t("Постоянные разрешения","Standing permissions")+" · "+doc.grants.length));
    if (!doc.grants.length) permissions.append(element("small",t("Разрешений пока нет","No grants yet")));
    doc.grants.forEach(g=>permissions.append(row(g.summary,button(t("Отозвать","Revoke"),()=>control("revoke",g.id)))));
    sections.push(permissions,element("h2",t("Последние действия","Recent actions")));
    const groups = new Map();
    for (const e of [...doc.events].reverse()) {
      const id = e.run || e.id;
      if (!groups.has(id)) groups.set(id,[]);
      groups.get(id).unshift(e);
    }
    if (!groups.size) sections.push(element("small",t("Действий пока нет","No activity yet")));
    for (const [id,items] of groups) {
      const group = element("details"), last = items.at(-1);
      group.dataset.id=id; group.open=expanded.has(id);
      const name = items.find(e=>e.state==="start" && e.text!==items[0].text)?.text || items[0].text;
      const summary = element("summary",name);
      const time = new Date(last.ts*1000).toLocaleString(lang,{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"});
      summary.append(element("small",[time,channel(last.channel),status[last.state]].filter(Boolean).join(" · "),last.state));
      group.append(summary);
      for (const e of items) {
        const step = element("div","","row");
        const text = e.text.replaceAll("disk_free_MiB ",t("Свободно на диске, МиБ — ","Free disk, MiB — "))
          .replaceAll("ram_free_MiB ",t("Доступно ОЗУ, МиБ — ","Available RAM, MiB — "))
          .replaceAll("ram_MiB ",t("Всего ОЗУ, МиБ — ","Total RAM, MiB — "))
          .replaceAll("errors_1h ",t("Ошибок за час — ","Errors in 1h — "));
        step.append(element("time",clock(e.ts)),element("span",text),element("small",status[e.state]||"",e.state));
        group.append(step);
      }
      sections.push(group);
    }
    const pos = events.scrollTop;
    journal.replaceChildren(...sections);
    events.scrollTop=pos;
  }
  function draw(doc) {
    lastDoc = doc;
    const next = JSON.stringify([doc.mode,doc.model]);
    if (infoKey!==next) {
      infoKey=next;
      mode(doc.mode);
      const name = doc.model.replace(/^gpt-/i,"GPT-").replace(/^gemini-/i,"Gemini ");
      label($("#model"),doc.model).replaceChildren(icon("spark"),element("span",name));
    }
    const latest = id=>[...doc.events].reverse().find(e=>e.run===id)?.text;
    const watching = current === "terminal";
    const visibleRuns = watching ? doc.runs.filter(r=>doc.terminal?.some(s=>s.id===r.id&&!s.finished)) : doc.runs;
    const running = JSON.stringify([watching,visibleRuns,doc.events.at(-1)?.id]);
    if (running!==active) {
      active=running;
      const runs = visibleRuns.map(r=>{
        const div = element("div","","run");
        const caption = watching ? t("Вывод в реальном времени","Live output") : latest(r.id)||pages.activity[2];
        const view = option(watching?"terminal":"activity",caption,()=>tab(watching?"terminal":"activity"));
        const stop = option("stop",t("Стоп","Stop"),()=>control("stop",r.id));
        stop.className="danger";
        div.append(view,r.stop ? element("small",t("Остановка…","Stopping…")) : stop);
        return div;
      });
      $("#runs").replaceChildren(...runs);
      $("#runs").hidden = !runs.length;
      $("#terminal").classList.toggle("live",watching && !!runs.length);
    }
    renderJournal(doc);
    renderTerminal(doc);
  }
  let again=false;
  async function poll() {
    if (session && Date.now() >= expires) return end();
    if (!session || document.hidden || current === "panel") return;
    if (polling) {again=true;return;}
    polling=true;
    clearTimeout(pollTimer);
    let wait=6000;
    try {
      if (current==="chat" && progress) {
        const turn = progress;
        wait=450;
        const doc = await api("progress",{watch:turn.ref});
        if (turn!==progress || !session || current!=="chat") return;
        if (phases[doc.phase] && turn.status.textContent!==phases[doc.phase]) turn.status.textContent=phases[doc.phase];
        if (doc.activity) draw(doc.activity);
        const step = doc.steps?.at(-1) || "";
        const key = JSON.stringify([doc.briefs,step]);
        if (key===turn.previous || (!step && !doc.briefs?.length)) return;
        turn.previous=key;
        const stage=turn.stage;
        const notes=explanations(doc.briefs,stage.querySelector("details")?.open!==false);
        stage.replaceChildren();
        if (notes) stage.append(notes);
        if (step) stage.append(element("p",step));
        stage.hidden=false;
        if (followChat) bottom();
        return;
      }
      const doc = current==="terminal" ? await api("terminal",{targets:!sshLoaded}) : await api("activity");
      if (!session) return;
      draw(doc);
      if (doc.runs.length || busy) wait = current==="terminal"?350:800;
      else if (current==="terminal") wait=900;
      else if (!events.hidden) wait=2600;
    } catch (_) { if (session) notice(failed); }
    finally {
      polling=false;
      if (session) pollTimer=setTimeout(poll,again?0:wait);
      again=false;
    }
  }
  async function transcribe(blob, signal) {
    if (blob.size > 1048576) throw Object.assign(Error(t("До 1 МБ. Запишите короче или отправьте голосовое боту.",
      "Up to 1 MB. Try a shorter message or send voice directly to the bot.")),{status:413});
    const r = await api("voice",blob,signal);
    return r.text;
  }
  async function transcribeFile(file) {
    if (!file || !session || busy || recorder) return;
    setBusy(true,micBusy);
    try {
      const text = await transcribe(file);
      if (!session) return;
      if (!text) throw Error(micErrors.empty);
      const next = [field.value.trim(),text].filter(Boolean).join(" ");
      if (next.length > field.maxLength) throw Error(micErrors.full);
      field.value = next;
      voice = true;
      setBusy(false,review);
      field.oninput();
      field.focus();
    } catch (e) { if (session) setBusy(false,e.message || failed); }
  }
  mic.onclick = () => {
    if (recorder) return stopAudio(false);
    if (busy || !session || current!=="chat") return;
    if (!window.KaskadDictation) return setBusy(false,micErrors.unsupported);
    const wasVoice = voice;
    const info = element("span",t("Включаю микрофон…","Starting microphone…"));
    const cancel = button(t("Отмена","Discard"),()=>draft.cancel(true));
    let received = false;
    const draft = window.KaskadDictation({
      field, lang, transcribe,
      browserConsent:t("В K3 не настроено распознавание речи. Разрешить браузеру распознать речь? Браузер может передать аудио своему сервису.",
        "Speech recognition is not configured in K3. Allow the browser to transcribe speech? The browser may send audio to its own service."),
      onText() {
        received = voice = true;
        field.oninput();
      },
      onStatus(mode, sec) {
        const recording = mode !== "finishing";
        mic.disabled = !recording;
        if (mic.classList.contains("recording") !== recording) {
          mic.classList.toggle("recording",recording);
          label(mic,recording ? micStop : micBusy).replaceChildren(icon(recording ? "stop" : "mic"));
          mic.setAttribute("aria-pressed",String(recording));
        }
        const title = mode === "after" ? t("Текст после остановки","Text after stopping") :
          mode === "browser" ? t("Диктовка в браузере","Browser dictation") : t("Слушаю","Listening");
        info.textContent = recording ? title + " · " + sec + " / 60 " : micBusy;
      },
      onEnd(reason,message,discard) {
        recorder = null;
        if (discard) voice = wasVoice && !!field.value.trim();
        mic.classList.remove("recording");
        mic.setAttribute("aria-pressed","false");
        label(mic,micLabel).replaceChildren(icon("mic"));
        setBusy(false,reason ? message || micErrors[reason] || failed : received && !discard ? review : "");
        field.oninput();
        if (reason === "denied" || reason === "unsupported") {
          hint.append(button(t("Выбрать аудио","Choose audio"),()=>$("#audio").click()));
        }
      }
    });
    recorder = draft;
    setBusy(false);
    mic.disabled = true;
    hint.replaceChildren(info,cancel);
    draft.start(voiceCaps);
  };
  $("#audio").onchange = ev => { const f = ev.target.files[0]; ev.target.value = ""; transcribeFile(f); };
  document.addEventListener("keydown",ev=>{ if (ev.key === "Escape") recorder?.cancel(true); });
  const fill = text=>{
    if (busy || recorder) return;
    if (field.value.trim()) {
      field.focus();
      hint.textContent = t("Сначала отправьте или очистите черновик.","Send or clear your draft first.");
      return;
    }
    field.value=text;
    voice=false;
    field.oninput();
    field.focus();
  };
  function welcome() {
    const w=element("div","","welcome");
    w.append(icon("spark"),element("h1",t("Чем помочь?","How can I help?")),
      element("p",t("Напишите или продиктуйте задачу для K3. За выполнением можно следить в терминале.","Type or dictate a task for K3. Follow its progress in Terminal.")),
      entry("server",t("Выбрать сервер для проверки","Choose a server to check"),()=>{ if(!busy&&!recorder) request("chat",{text:"/ssh"}); }),
      entry("pulse",t("Проверить стабильность выходов","Check exit stability"),()=>fill(t("Проверь стабильность выходов за сегодня","Check exit stability today"))),
      entry("route",t("Разобраться с маршрутом","Explain a route"),()=>fill(t("Проверь, через какой выход идёт трафик к ","Check which exit handles traffic for "))));
    thread.append(w);
  }
  $("#more").append(icon("plus"));
  $("#more").onclick=ev=>pop(ev.currentTarget,[
    option("server",t("Серверы · SSH","Servers · SSH"),()=>request("chat",{text:"/ssh"})),
    option("pulse",t("Диагностика K3","K3 diagnostics"),diagnostic),
    option("file",t("Выбрать аудио","Choose audio"),()=>$("#audio").click())
  ],"bottom");
  $("#model").onclick=ev=>pop(ev.currentTarget,[element("p",(lastDoc?.model||"K3")+"\n"+t("Сменить модель можно в настройках ИИ в веб-панели.","Change the model in AI settings in the web panel."))],"bottom");
  $("#mode").onclick=ev=>pop(ev.currentTarget,Object.entries(modes).map(([value,title])=>
    option(value===lastDoc?.mode?"check":"shield",title,()=>{
      if (value===lastDoc?.mode || busy || recorder) return;
      const cmd=t("Включи режим "+title,"Set mode "+value);
      say(cmd,"me");
      request("chat",{text:cmd});
    })),"bottom");
  $("#send").append(icon("send"));
  mic.append(icon("mic"));
  field.oninput=()=>{
    if (!field.value) {
      voice=false;
      if (!busy && !recorder) hint.replaceChildren();
    }
    $("#send").disabled=busy || !!recorder || !field.value.trim();
    field.rows=Math.min(6,Math.max(1,field.value.split("\n").length));
  };
  field.onkeydown=e=>{ if (e.key==="Enter" && !e.shiftKey && !e.isComposing && !matchMedia("(pointer:coarse)").matches) { e.preventDefault();send(); }};
  $("#composer").onsubmit=e=>{e.preventDefault();send();};
  document.addEventListener("visibilitychange",()=>{if (document.hidden) {if (recorder) stopAudio(true);} else poll();});
  window.addEventListener("pagehide", () => { if (session) end(); else stopAudio(true); });
  const telegramWeb = "https://web.telegram.org";
  function telegramEvent(eventType,eventData={}) {
    if (window.TelegramWebviewProxy?.postEvent) window.TelegramWebviewProxy.postEvent(eventType,JSON.stringify(eventData));
    else if (window.parent!==window) window.parent.postMessage(JSON.stringify({eventType,eventData}),telegramWeb);
  }
  let backVisible = false;
  function setBackButton(visible) {
    if (visible === backVisible) return;
    backVisible = visible;
    telegramEvent("web_app_setup_back_button",{is_visible:visible});
  }
  function receiveEvent(type) {
    if (type !== "back_button_pressed" || !session || !backVisible) return;
    if (opener) dismissPopup();
    else history.back();
  }
  // Telegram Web sends postMessage. Native clients call a WebView callback.
  window.addEventListener("message",event=>{
    if (event.source !== window.parent || event.origin !== telegramWeb) return;
    try {
      const data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
      receiveEvent(data?.eventType);
    } catch (_) {}
  });
  window.Telegram = window.Telegram || {};
  window.Telegram.WebView ||= {};
  window.Telegram.WebView.receiveEvent = receiveEvent;
  window.TelegramGameProxy_receiveEvent = receiveEvent;
  window.TelegramGameProxy ||= {};
  window.TelegramGameProxy.receiveEvent = receiveEvent;
  setLanguage(initialLang);
  telegramEvent("web_app_ready");
  telegramEvent("web_app_expand");
  if (!signed) {end();return;}
  const gate=$("#gate"), loading=gate.cloneNode(true), startup=new AbortController();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) gate.querySelector("svg[role=img]")?.pauseAnimations?.();
  const deadline=setTimeout(()=>startup.abort(),20000);
  gate.setAttribute("aria-label",t("Проверяю вход…","Signing in…"));
  api("login",{data:signed},startup.signal).then(async r=>{
    if (!r.session) return end();
    session=r.session;
    voiceCaps=r.voice;
    setLanguage(r.lang);
    mode(r.mode);
    expires = Date.now() + 1800000;
    expireTimer = setTimeout(end, 1800000);
    initialLook = r.appearance;
    applyTheme(initialLook?.theme === "system" ?
      (lightSystem.matches ? "light" : "dark") : initialLook?.theme);
    tab(startChat?"chat":"panel");
    if (startChat) gate.hidden=true;
  }).catch(end).finally(()=>{
    clearTimeout(deadline);
    gate.removeAttribute("aria-label");
  });
  signed="";
})();
