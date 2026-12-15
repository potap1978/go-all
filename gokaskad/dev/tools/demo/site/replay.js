/* Kaskad K-3 demo — the installer replay: plays window.KASKAD_REPLAY[lang] (tools/demo/install-replay.json) in a
   terminal of the page. Events: chapter, cmd (typed after the prompt), out (a line; {green}…{/} colours), ask (a
   prompt and the typed answer), bar (a step that waits: dots, then the next ✓ line replaces it), wait, clear.
   Play/pause, restart, speed 1×/2×/4×, a jump to any chapter (the events before it are applied at once), to the end.
   Text only through textContent; no inline styles (CSP): the width of the progress goes through the CSSOM. */
(function () {
  "use strict";
  var D = window.KaskadDemo, R = window.KASKAD_REPLAY;
  var scr = document.getElementById("kd-scr");
  if (!D || !R || !scr) return;
  var t = D.t;
  var EV = R[D.lang] || R.ru || [];
  var PROMPT = "root@demo-node:~# ";
  var COLORS = ["green", "red", "yellow", "cyan", "magenta", "dim", "bold"];
  var playBtn = document.getElementById("kd-play"), prog = document.getElementById("kd-prog");
  var chapOl = document.getElementById("kd-chap"), speedBox = document.getElementById("kd-speed");
  var S = { gen: 0, playing: true, speed: 1, i: 0, line: null, cursor: null, done: false };

  // ── the screen ──
  function nearBottom() { return scr.scrollHeight - scr.scrollTop - scr.clientHeight < 40; }
  function toBottom() { scr.scrollTop = scr.scrollHeight; }
  function cursorTo(line) {
    if (!S.cursor) { S.cursor = document.createElement("span"); S.cursor.className = "kd-cur"; S.cursor.setAttribute("aria-hidden", "true"); }
    line.append(S.cursor);
  }
  function newLine(qr) {
    var follow = nearBottom();
    var ln = document.createElement("span");
    ln.className = "kd-ln" + (qr ? " kd-ln--qr" : "");
    scr.append(ln);
    S.line = ln;
    cursorTo(ln);
    if (follow) toBottom();
    return ln;
  }
  function addText(ln, text, cls) {
    if (!text) return;
    var node = cls ? document.createElement("span") : document.createTextNode(text);
    if (cls) { node.className = cls; node.textContent = text; }
    if (S.cursor && S.cursor.parentNode === ln) ln.insertBefore(node, S.cursor); else ln.append(node);
  }
  // «{green}✓{/} text» → pieces with classes kd-c-<colour>
  function markup(ln, s) {
    var stack = [], re = /\{(green|red|yellow|cyan|magenta|dim|bold)\}|\{\/\}/g, at = 0, m;
    var cls = function () { return stack.length ? stack.map(function (c) { return "kd-c-" + c; }).join(" ") : ""; };
    while ((m = re.exec(s))) {
      addText(ln, s.slice(at, m.index), cls());
      if (m[1] && COLORS.indexOf(m[1]) >= 0) stack.push(m[1]); else stack.pop();
      at = re.lastIndex;
    }
    addText(ln, s.slice(at), cls());
  }
  var isQr = function (s) { return s.length > 8 && /^[\s█▀▄]+$/.test(s) && /[█▀▄]/.test(s); };

  // ── time: only while playing, faster with the speed; a newer run (gen) stops the old one ──
  function sleep(ms, my, fast) {
    if (fast || ms <= 0) return Promise.resolve();
    return new Promise(function (res) {
      var left = ms, last = performance.now();
      (function tick() {
        if (my !== S.gen) { res(); return; }
        var now = performance.now();
        if (S.playing) left -= (now - last) * S.speed;
        last = now;
        if (left <= 0) { res(); return; }
        setTimeout(tick, Math.max(10, Math.min(60, left / S.speed)));
      }());
    });
  }
  async function type(ln, text, cls, my, fast, per) {
    if (fast) { addText(ln, text, cls); return; }
    for (var k = 0; k < text.length; k++) {
      if (my !== S.gen) return;
      addText(ln, text[k], cls);
      await sleep(per, my, false);
    }
  }

  // ── chapters ──
  var CH = [];
  EV.forEach(function (e, i) { if (e.k === "chapter") CH.push({ i: i, s: e.s }); });
  var chapBtns = CH.map(function (c, n) {
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = c.s;
    b.addEventListener("click", function () { jump(c.i); });
    var li = document.createElement("li");
    li.append(b);
    chapOl.append(li);
    return b;
  });
  function markChapter(i) {
    var cur = -1;
    CH.forEach(function (c, n) { if (c.i <= i) cur = n; });
    chapBtns.forEach(function (b, n) {
      if (n === cur) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
      b.classList.toggle("is-done", n < cur || (S.done && n === cur));
    });
  }

  async function exec(e, my, fast) {
    switch (e.k) {
      case "chapter": markChapter(S.i); break;
      case "clear": scr.replaceChildren(); S.line = null; newLine(false); break;
      case "cmd": {
        var ln = S.line && !S.line.textContent ? S.line : newLine(false);
        addText(ln, PROMPT, "kd-c-prompt");
        await sleep(500, my, fast);
        await type(ln, e.s, "", my, fast, 28);
        await sleep(350, my, fast);
        newLine(false);
        break;
      }
      case "out": {
        var o = S.line && !S.line.textContent && !S.line.classList.contains("kd-ln--qr") && !isQr(e.s) ? S.line : newLine(isQr(e.s));
        if (isQr(e.s) && !o.classList.contains("kd-ln--qr")) o.classList.add("kd-ln--qr");
        markup(o, e.s);
        newLine(false);
        await sleep(isQr(e.s) ? 6 : 45, my, fast);
        break;
      }
      case "ask": {
        var a = S.line && !S.line.textContent ? S.line : newLine(false);
        markup(a, e.s);
        await sleep(1100, my, fast);
        await type(a, e.a || "", "kd-c-ans", my, fast, 140);
        await sleep(e.a ? 300 : 500, my, fast);
        newLine(false);
        break;
      }
      case "bar": {
        var b = S.line && !S.line.textContent ? S.line : newLine(false);
        addText(b, "  ⏳ " + e.s + " ", "kd-c-yellow");
        var ms = Math.max(600, e.ms || 1500), dots = Math.max(2, Math.round(ms / 600));
        for (var d = 0; d < dots; d++) {
          if (fast || my !== S.gen) break;
          await sleep(ms / dots, my, false);
          addText(b, ".", "kd-c-yellow");
        }
        if (my === S.gen) { b.replaceChildren(); cursorTo(b); }       // the ✓ line comes in its place
        break;
      }
      case "wait": await sleep(e.ms || 500, my, fast); break;
      default: break;
    }
  }

  async function run(from, upto) {
    var my = ++S.gen;
    S.done = false;
    if (from === 0) { scr.replaceChildren(); S.line = null; newLine(false); }
    for (S.i = from; S.i < EV.length; S.i++) {
      if (my !== S.gen) return;
      var fast = S.i < upto;
      await exec(EV[S.i], my, fast);
      if (my !== S.gen) return;
      prog.style.width = Math.round((S.i + 1) / EV.length * 100) + "%";
      if (fast && S.i + 1 === upto) toBottom();
    }
    S.done = true;
    S.playing = false;
    markChapter(EV.length);
    paint();
  }
  function jump(i) { S.playing = true; paint(); run(0, i); }

  // ── controls ──
  function paint() {
    playBtn.textContent = S.done ? t("▶ Ещё раз", "▶ Play again") : S.playing ? t("❚❚ Пауза", "❚❚ Pause") : t("▶ Дальше", "▶ Play");
    playBtn.setAttribute("aria-pressed", S.playing ? "true" : "false");
    speedBox.querySelectorAll("button").forEach(function (b) { b.setAttribute("aria-pressed", Number(b.value) === S.speed ? "true" : "false"); });
  }
  speedBox.setAttribute("aria-label", t("Скорость", "Speed"));
  [1, 2, 4].forEach(function (v) {
    var b = document.createElement("button");
    b.type = "button";
    b.value = String(v);
    b.textContent = v + "×";
    b.addEventListener("click", function () { S.speed = v; paint(); });
    speedBox.append(b);
  });
  playBtn.addEventListener("click", function () {
    if (S.done) { S.playing = true; paint(); run(0, 0); return; }
    S.playing = !S.playing;
    paint();
  });
  document.getElementById("kd-restart").addEventListener("click", function () { S.playing = true; paint(); run(0, 0); });
  document.getElementById("kd-end").addEventListener("click", function () { S.playing = true; paint(); run(0, EV.length); });
  paint();
  run(0, 0);
}());
