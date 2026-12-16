"""The page of a one-time link: the panel's ``<base>/login?t=…`` (kaskad.panel.api) and the quick setup's
``/setup-<secret>/?t=…`` (kaskad.setup.web). HUNT-security 2026-11-15 S-1.

A GET never spends a link. Link-preview robots of messengers and mail scanners fetch every address they see (a link of
``kaskadctl panel link`` or of the SSH menu is meant to be copied); when the first GET redeemed it, the robot got the
admin session (or the wizard, bound to ITS address) and the owner «ссылка устарела». Now:

  * GET of a known preview robot (``userpage.is_bot``, the list of /p/) — the 404 of an empty site; the link is not
    even looked at (no oracle, nothing spent, nothing bound);
  * GET of anyone else — the caller checks the link WITHOUT spending it (a dead one goes to «?link=…» as before) and
    answers ``page()``: the language of the server, the look of the panel's sign-in card (its own boot.js,
    tokens.css, components.css + linkin.css), one button «Войти». The token is only in the hidden field of the POST
    form; ``Cache-Control: no-store``, ``Referrer-Policy: no-referrer``, ``X-Robots-Tag: noindex`` (and the server's
    CSP: ``script-src 'self'``, ``form-action 'self'``);
  * the button (``linkin.js``) — after a real press only (``event.isTrusted``: a click made by a script, e.g. the
    ``element.click()`` of a scanner, is not a person; the /p/ rule) — POSTs the token and (panel only) the selected session duration as JSON with
    ``X-Kaskad-Admin: 1``; only that POST spends the link and sets the session cookie; the page then goes to the panel
    or the wizard itself (``./``, or ``./?link=<why>`` when the link died meanwhile);
  * the POST (``posted()``): the server's CSRF first (the route is ``csrf=True``: ``X-Kaskad-Admin``, no foreign
    ``Origin``, no ``Sec-Fetch-Site: cross-site``), then here: not a robot, JSON only, ``Sec-Fetch-Site`` same-origin
    or none (absent — an old browser — passes: the custom header already needs the page's own origin). Anything
    else — the 404, nothing spent;
  * ``auto`` — the wizard's own move to the domain (``link.issue_move``: the browser that holds the session opens
    that address itself, nobody copies it): the page presses the button by itself.

The answers of the POST (``answer``): 200 ``{"ok": true}`` + the cookie; 429 ``{"ok": false, "link": "limit"}``; 410
``{"ok": false, "link": "expired" | "used" | …}``.
"""

import html
import re

from . import auth, lang as weblang
from .routes import Response, json_response
from ..i18n import tr

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")          # auth.redeem_link and setup.link.redeem take the same
WHY_RE = re.compile(r"^[a-z]{1,16}$")
HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
}
# kind -> (title, text, the address of the POST relative to the page)
KINDS = {
    "panel": ("panel.linkpage.title", "panel.linkpage.text", "login"),
    "setup": ("panel.linkpage.setupTitle", "panel.linkpage.setupText", "api/setup/link"),
}
# the logo of the panel (icons.js «logo», the 16x16 grid): drawn here, the page loads no icons.js
LOGO = ('<svg viewBox="0 0 16 16" width="22" height="22" fill="currentColor" aria-hidden="true" focusable="false">'
        '<path d="M2 2.5h8.5v2.75H2zM4.75 6.625h8.5v2.75h-8.5zM7.5 10.75H16v2.75H7.5z"/></svg>')
_PAGE = (
    '<!doctype html>\n'
    '<html lang="{lang}" data-hero="" data-theme="dark" data-tint="neutral" data-density="detailed" data-btn="pill" '
    'data-cards="shadow" data-fs="m" data-vibrant="false" data-motion="on" data-device="desktop">\n'
    '<head>\n'
    '  <meta charset="utf-8">\n'
    '  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
    '  <meta name="color-scheme" content="light dark">\n'
    '  <meta name="referrer" content="no-referrer">\n'
    '  <meta name="robots" content="noindex, nofollow">\n'
    '  <link rel="icon" href="data:,">\n'
    '  <title>{title}</title>\n'
    '  <script src="boot.js?v={v}"></script>\n'
    '  <link rel="stylesheet" href="tokens.css?v={v}">\n'
    '  <link rel="stylesheet" href="components.css?v={v}">\n'
    '  <link rel="stylesheet" href="linkin.css?v={v}">\n'
    '  <script defer src="linkin.js?v={v}"></script>\n'
    '</head>\n'
    '<body>\n'
    '  <main class="kk-lk">\n'
    '    <form class="kk-lk__box" id="kk-link" method="post" action="{api}" data-api="{api}" data-go="./"{auto}>\n'
    '      <div class="kk-lk__logo">{logo}</div>\n'
    '      <h1 class="kk-lk__t">{title}</h1>\n'
    '      <p class="gx-p">{text}</p>\n'
    '      <input type="hidden" name="t" value="{token}">\n'
    '{duration}'
    '      <button type="submit" disabled class="ga-btn ga-btn--primary ga-btn--full">{go}</button>\n'
    '      <p class="gx-hint gx-hint--bad" id="kk-link-err" role="alert" hidden>{failed}</p>\n'
    '      <noscript><p class="gx-hint gx-hint--bad">{noscript}</p></noscript>\n'
    '    </form>\n'
    '  </main>\n'
    '</body>\n'
    '</html>\n')


def robot(req):
    """A known link-preview or mail-scanning robot (the list of the person's page /p/)."""
    from .userpage import is_bot
    return is_bot((req.headers or {}).get("user-agent", ""))


def not_found():
    """The 404 of an empty site — what a robot gets (nothing tells it whether the link exists)."""
    from .userpage import not_found as nf
    return nf()


def token_ok(token):
    return isinstance(token, str) and bool(TOKEN_RE.match(token))


def _version():
    try:
        from . import server
        return server.STATIC.version
    except Exception:                       # noqa: BLE001 — no version: the files load without the cache mark
        return "0"


def _duration_field(lang):
    labels = (tr("panel.auth.sessionHour", lang), tr("panel.auth.sessionDay", lang),
              tr("panel.auth.sessionWeek", lang), tr("panel.auth.sessionMonth", lang),
              tr("panel.auth.session90", lang))
    options = "".join('<option value="%d">%s</option>' % (ttl, html.escape(label))
                      for ttl, label in zip(auth.SESSION_TTLS, labels))
    return ('      <label class="gx-field"><span class="gx-field__l">%s</span>'
            '<select class="gx-input gx-input--lg" name="session_ttl" autocomplete="off">%s</select>'
            '<span class="gx-hint">%s</span></label>\n' %
            (html.escape(tr("panel.auth.sessionFor", lang)), options, html.escape(tr("panel.auth.sessionHint", lang))))


def page(kind, token, auto=False, lang=None):
    """The page with the button (200). ``token`` must be ``token_ok`` (the caller checked it is alive); every value
    is escaped, the token goes only into the hidden field of the form."""
    if kind not in KINDS or not token_ok(token):
        raise ValueError("linkpage: kind or token")
    lang = weblang.norm(lang) or weblang.server_lang()
    title, text, api = KINDS[kind]
    esc = html.escape                                                # quote=True: the values of attributes too
    body = _PAGE.format(lang=lang, title=esc(tr(title, lang)), text=esc(tr(text, lang)), api=esc(api),
                        duration=_duration_field(lang) if kind == "panel" else "",
                        v=esc(_version()), auto=' data-auto=""' if auto else "", logo=LOGO, token=esc(token),
                        go=esc(tr("panel.linkpage.go", lang)), failed=esc(tr("panel.linkpage.failed", lang)),
                        noscript=esc(tr("panel.linkpage.noscript", lang)))
    return Response(200, body.encode("utf-8"), dict(HEADERS))


_NOJS = (
    '<!doctype html>\n'
    '<html lang="{lang}">\n'
    '<head>\n'
    '  <meta charset="utf-8">\n'
    '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
    '  <meta name="referrer" content="no-referrer">\n'
    '  <meta name="robots" content="noindex, nofollow">\n'
    '  <link rel="icon" href="data:,">\n'
    '  <title>{title}</title>\n'
    '</head>\n'
    '<body>\n'
    '  <main>\n'
    '    <h1>{title}</h1>\n'
    '    <p>{text}</p>\n'
    '  </main>\n'
    '</body>\n'
    '</html>\n')


def nojs(lang=None):
    """REV-26 S1-d: what the button posted without the script gets (a form, no X-Kaskad-Admin: the server's CSRF
    check refuses it before any handler — the link is not spent): a plain page (403) in the server's language instead
    of the raw JSON of the refusal. No token, no script, no style of ours."""
    lang = weblang.norm(lang) or weblang.server_lang()
    esc = html.escape
    body = _NOJS.format(lang=lang, title=esc(tr("panel.linkpage.noscript", lang)),
                        text=esc(tr("panel.linkpage.nojsAgain", lang)))
    return Response(403, body.encode("utf-8"), dict(HEADERS))


def nojs_form(headers):
    """A plain form post of the page (the browser without the script): its Content-Type."""
    ct = ((headers or {}).get("content-type") or "").split(";")[0].strip().lower()
    return ct in ("application/x-www-form-urlencoded", "multipart/form-data")


def posted(req):
    """The token of a POST the page's button made, or None (the caller answers ``not_found()``): a robot, not JSON
    (a form posted without the script), another site, no token of the right form."""
    h = req.headers or {}
    if robot(req):
        return None
    if h.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return None
    if (h.get("sec-fetch-site") or "same-origin").strip().lower() not in ("same-origin", "none"):
        return None
    try:
        t = req.json().get("t")
    except Exception:                       # noqa: BLE001 — HttpError 400 of a broken body: the same «no»
        return None
    return t if token_ok(t) else None


def answer(why=None, cookie=None):
    """The answer of the POST: ``why`` None — 200 ``{"ok": true}`` with ``cookie`` (Set-Cookie); "limit" — 429; any
    other reason the link did not open — 410 ``{"ok": false, "link": why}``."""
    if why is None:
        return json_response({"ok": True}, headers={"Set-Cookie": cookie} if cookie else None)
    why = why if WHY_RE.match(str(why)) else "expired"
    return json_response({"ok": False, "link": why}, status=429 if why == "limit" else 410)
