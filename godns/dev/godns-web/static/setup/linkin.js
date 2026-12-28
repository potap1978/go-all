/* goDNS Pro — One-time setup link redeem script (CSP: script-src 'self').
 *
 * Security invariants (HUNT-security S-1):
 *  - GET /setup-<secret>/?t=<token> NEVER redeems a token (immune to preview bots).
 *  - Scrubs ?t= from the address bar and browser history immediately via replaceState.
 *  - Redeems ONLY via POST JSON + X-GoDNS-Admin: 1 after a real user click
 *    (event.isTrusted !== false), except authenticated IP->domain handoff (data-auto).
 *  - Never declares a variable named `t` (check-webui-strings.py shadow guard).
 */
(function () {
  "use strict";
  var form = document.getElementById("gd-link");
  if (!form) return;
  var btn = form.querySelector("button[type=submit]");
  var err = document.getElementById("gd-link-err");
  var field = form.elements.namedItem("t");
  var busy = false;
  try {
    history.replaceState(null, "", location.pathname);
  } catch (e) {
    /* Older browser: ignore history rewrite failure. */
  }

  function showFail() {
    busy = false;
    if (btn) btn.disabled = false;
    if (err) err.hidden = false;
  }

  function onDone(res) {
    var target = form.getAttribute("data-go") || "./";
    if (res && res.ok === true) {
      location.replace(target);
      return;
    }
    if (res && typeof res.link === "string" && /^[a-z]{1,16}$/.test(res.link)) {
      location.replace(target + "?link=" + res.link);
      return;
    }
    showFail();
  }

  function submitRedeem() {
    if (busy || !field) return;
    busy = true;
    if (btn) btn.disabled = true;
    if (err) err.hidden = true;
    fetch(form.getAttribute("data-api") || "api/setup/link", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-GoDNS-Admin": "1"
      },
      body: JSON.stringify({ t: field.value })
    })
      .then(function (resp) {
        return resp.json().catch(function () {
          return null;
        });
      })
      .then(onDone, showFail);
  }

  if (btn) {
    btn.addEventListener("click", function (ev) {
      ev.preventDefault();
      if (ev.isTrusted === false) return;
      submitRedeem();
    });
  }
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
  });

  if (form.hasAttribute("data-auto")) {
    submitRedeem();
  } else if (btn) {
    btn.disabled = false;
  }
})();
