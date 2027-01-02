/* Kaskad — the page of a one-time link (the panel's <base>/login?t=…, the wizard's /setup-<secret>/?t=…; the server
   side and why — lib/kaskad/panel/linkpage.py, HUNT-security 2026-11-15 S-1).

   The GET of the link spends nothing: a link-preview robot that fetches it gets this page and no session. The link is
   spent by a POST of the button «Войти» — and only after a real press (event.isTrusted: a click made by a script,
   such as element.click() of a link scanner, is not a person; the rule of the person's page /p/). The POST carries
   X-Kaskad-Admin: 1 (the panel's CSRF rule) and the token as JSON; the server answers {ok: true} with the session
   cookie, or {ok: false, link: "<why>"} — the page then goes to the panel or the wizard: "./" or "./?link=<why>"
   (they explain an expired link, the limit and so on). The token leaves the address bar at once (history too): from
   then on it is only in the hidden field of the form. External file: CSP script-src 'self'. */
(function () {
  "use strict";
  var form = document.getElementById("kk-link");
  if (!form) return;
  var btn = form.querySelector("button[type=submit]");
  var err = document.getElementById("kk-link-err");
  var field = form.elements.namedItem("t");
  var duration = form.elements.namedItem("session_ttl");  // only the panel, never the setup wizard
  var busy = false;
  try { history.replaceState(null, "", location.pathname); } catch (e) { /* an old browser: the address stays */ }

  function fail() {
    busy = false;
    btn.disabled = false;
    if (duration) duration.disabled = false;
    if (err) err.hidden = false;
  }
  function done(j) {
    var to = form.getAttribute("data-go") || "./";
    if (j && j.ok === true) { location.replace(to); return; }
    if (j && typeof j.link === "string" && /^[a-z]{1,16}$/.test(j.link)) { location.replace(to + "?link=" + j.link); return; }
    fail();
  }
  function go() {
    if (busy || !field) return;
    busy = true;
    btn.disabled = true;
    if (err) err.hidden = true;
    var body = { t: field.value };
    if (duration) {
      body.session_ttl = Number(duration.value);
      duration.disabled = true;
    }
    var ac = typeof AbortController === "function" ? new AbortController() : null;
    var timer = ac ? setTimeout(function () { ac.abort(); }, 20000) : null;
    function clearT() { if (timer) { clearTimeout(timer); timer = null; } }
    var opts = {
      method: "POST", credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Kaskad-Admin": "1" },
      body: JSON.stringify(body)
    };
    if (ac) opts.signal = ac.signal;
    fetch(form.getAttribute("data-api"), opts).then(function (r) {
      return r.json().catch(function () { return null; });
    }).then(function (j) { clearT(); done(j); }, function () { clearT(); fail(); });
  }

  btn.addEventListener("click", function (ev) {
    ev.preventDefault();
    if (ev.isTrusted === false) return;              // a script's click is not a person's
    go();
  });
  // the form never submits itself: not by Enter, not by requestSubmit() of a script — only the press above
  form.addEventListener("submit", function (ev) { ev.preventDefault(); });
  // the wizard's own move to the domain (the browser with the session opened this address itself): no person to wait for
  if (form.hasAttribute("data-auto")) go();
  else btn.disabled = false;
}());
