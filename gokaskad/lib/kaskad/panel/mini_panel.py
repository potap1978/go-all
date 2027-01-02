"""Serve the actual K3 UI inside Telegram, without granting a panel session.

Only operations shared with the private bot and the panel's appearance are writable.
Secrets, account integration, backups, the admin login and the web AI channel cannot
be reached with an initData login. New panel routes are closed by default.
"""
import functools
import gzip
import json
import re

from ..bot import config
from ..errors import KaskadError
from . import lang, routes, sse
from .mini_paths import BASE, PANEL
from .routes import HttpError, Request, Response, json_response, route

_CSP = ("default-src 'none'; img-src 'self' data:; font-src 'self'; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'self' https://web.telegram.org "
        "https://*.web.telegram.org; base-uri 'none'; form-action 'none'")
_CSS = re.compile(rb'<link rel="stylesheet" href="([\w.-]+\.css)(\?v=[^"]+)">')
_JS = re.compile(rb'<script defer src="([\w.-]+\.js)(\?v=[^"]+)"></script>')


@functools.lru_cache(maxsize=1)
def _bundle(static, version):
    """Use index.html as the only manifest, in its original order. Reduce
    cold-start requests in a WebView, including behind older /p/ proxies."""
    html = static.entries["index.html"][0]
    html = html.replace(b"<head>", b'<head>\n  <script src="telegram-panel.js?v=' +
                        version.encode("ascii") + b'"></script>', 1)
    bundles = {}
    for rx, name, sep in ((_CSS, "k3.css", b"\n"), (_JS, "k3.js", b"\n;\n")):
        matches = list(rx.finditer(html))
        data = sep.join(static.entries[m.group(1).decode("ascii")][0] for m in matches)
        bundles[name] = (data, gzip.compress(data, 5, mtime=0))
        first = matches[0].group().replace(matches[0].group(1), name.encode("ascii"))
        html = html[:matches[0].start()] + first + rx.sub(b"", html[matches[0].end():])
    return html, bundles


def panel_template(static):
    """Inert iOS boot markup from the same packaged index as the /panel/ frame."""
    index = static.entries["index.html"][0]
    attrs = index.split(b"<html ", 1)[1].split(b">", 1)[0]
    attrs = attrs.replace(b"__KASKAD_LANG__", lang.server_lang().encode("ascii"))
    # The shell already owns the loading animation and loads one CSS bundle.
    body = index.split(b"<!-- k3-panel-body -->", 1)[1].split(b"<script ", 1)[0]
    return (b'<template id="panelTemplate" data-version="' + static.version.encode("ascii") +
            b'"><div ' + attrs + b'>' + body + b'</div></template>')


@route("GET", PANEL, auth="public")
def panel_asset(req):
    from . import server
    name = req.path[len(BASE):]
    static = server.STATIC
    if name not in ("", "k3.css", "k3.js"):
        if name.startswith("static/"):
            name = name[len("static/"):]
        return server.static_response(req, "miniapp/panel.js" if name == "telegram-panel.js" else name)
    html, bundles = _bundle(static, static.version)
    if not name:
        return Response(200, html.replace(b"__KASKAD_LANG__", lang.server_lang().encode("ascii")), {
            "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": _CSP,
            "Cache-Control": "no-store", "X-Frame-Options": []})
    data, compressed = bundles[name]
    headers = {"Content-Type": server.TYPES["." + name.split(".")[-1]], "Vary": "Accept-Encoding",
               "Cache-Control": "public, max-age=31536000, immutable" if req.query.get("v") == static.version else "no-cache"}
    if server._accepts_gzip(req.headers.get("accept-encoding")):
        data = compressed
        headers["Content-Encoding"] = "gzip"
    return Response(200, data, headers)


# Keep an exact list. Some GET handlers create bearer links, reveal tokens,
# contact remote hosts, or return files. They must not become accessible by
# adding a wildcard for a family of URLs.
_READ = frozenset("""
    appearance intro overview forwards hosting gw gw/nodes gw/inbounds gw/tt
    gw/people gw/offers gw/exits gw/exits/fp gw/exits/hour gw/exits/activity
    gw/activity gw/awg/engine gw/policy gw/ugroups gw/templates gw/reissue
    gw/speedtest gw/limits gw/metrics gw/net gw/media gw/v6
    gw/addresses gw/xray/status gw/vless/ask gw/vless/masks gw/probes/speed
    site site/categories site/templates site/shared443 rules rules/lists
    rules/custom-lists rules/priority rules/priority/items rules/doh rules/opencck-sites
    opencck-sites scheme host/health host/history host/score host/synth host/bench
    host/bench/schedule host/bench/compare host/tariff host/speed/budget
""".split())
_DETAIL = re.compile(
    r"host/bench/[a-f0-9]{10}|"
    r"gw/(?:exits/e-[a-f0-9]{10}(?:-[0-9]{1,4})?/(?:history|transitions)"
    r"|(?:users/u|devices/d)-[a-f0-9]{8}/(?:activity|limits)"
    r"|users/u-[a-f0-9]{8}/stats|ugroups/ug-[a-f0-9]{6}(?:/paths)?"
    r"|templates/(?:t-[a-f0-9]{6}|b-[a-z0-9-]{1,32})"
    r"|cfg/(?:user|device|ugroup)/(?:[ud]-[a-f0-9]{8}|ug-[a-f0-9]{6}))")
_WRITE = {
    "POST": re.compile(r"(?:forwards|rules/dry-run|gw/(?:trace|mtu|awg/engine|users|devices|devices/d-[a-f0-9]{8}/reset)"
                       r"|site/(?:dns|cert|check|template|templates/check))"),
    "PUT": re.compile(r"(?:appearance|gw/(?:users/u|devices/d)-[a-f0-9]{8}/route|site/(?:domain|mode|use))"),
    "DELETE": re.compile(r"(?:forwards/(?:tcp|udp)/[0-9]{1,5}|gw/devices/d-[a-f0-9]{8}|site/domain)"),
}
_API = r"/p/k3-ai/panel/api/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*"


def _permission(req, name, owner):
    if req.method == "GET":
        return name in _READ or _DETAIL.fullmatch(name)
    if name == "lang":
        return req.method == "POST" and owner
    if req.method not in _WRITE or not _WRITE[req.method].fullmatch(name):
        return False
    if name in ("gw/users", "gw/devices") or name.endswith("/route"):
        from . import api
        via, fail = api._route_args(req.json())
        if (via not in (None, "inherit", "pool", "group:main", "direct", "block")
                and not re.fullmatch(r"exit:e-[a-f0-9]{10}", via)):
            return False
        if fail not in (None, "direct", "block"):
            return False
    if name in ("gw/awg/engine", "forwards") and req.json().get("force"):
        return False
    if name in ("site/mode", "site/template") and req.json().get("confirm_sha"):
        return False  # staged content and approval of a new source revision are web-only
    if name == "site/cert" and req.json().get("staging"):
        return False
    if name == "gw/devices":
        # gateway._candidates allows every installed protocol at creation.
        # Receiving a key/QR afterwards is a different, private bot action.
        from ..gw import model
        from .. import state
        access = req.json().get("access")
        installed = model.installed_kinds(state.load())
        return isinstance(access, list) and bool(access) and all(k in installed for k in access)
    return True


def _site_fields(obj):
    # The same status document can be nested in a change or refusal.
    # Its staged preview carries a bearer link even on a read-only GET.
    return {k: v for k, v in obj.items() if k not in
            ("staging", "ptok", "preview_token", "panel_url", "panel_url_masked", "email")}


def _denied():
    return HttpError(403, "Sign in to the web panel to perform this action." if lang.current() == "en" else
                     "Для этого действия войдите в веб-панель.", code="panel_login_required")


@route("GET", _API, auth="public", head=False)
@route("POST", _API, auth="public", csrf=True)
@route("PUT", _API, auth="public", csrf=True)
@route("PATCH", _API, auth="public", csrf=True)
@route("DELETE", _API, auth="public", csrf=True)
def panel_api(req):
    from . import api, miniapp, server
    # Never inherit authentication from an SSH tunnel, cookies or a forwarded
    # prefix. GETs also need the session header and same-origin protection.
    origin = req.headers.get("origin")
    if (req.scheme != "https" or req.base or req.headers.get("x-kaskad-admin") != "1" or
            req.headers.get("sec-fetch-site", "") not in ("", "same-origin") or
            (origin and origin.lower() != "https://" + req.headers.get("host", "").lower())):
        raise HttpError(403, "Telegram")
    session, cfg, uid = miniapp.require_session(req)
    owner = str(uid) == cfg.chat_id
    name = req.path[len(BASE + "api/"):]
    if req.method == "GET":
        if name == "session":
            return json_response(dict(ok=True, auth=True, via="telegram", scheme=req.scheme, owner=owner,
                                      listener=req.listener, has={"activity": api._has_route("GET", "/api/gw/activity"),
                                                                  "github": False, "pending": False}))
        if name == "panel":
            # The web panel's response includes the unmasked private URL.
            return json_response(dict(ok=True, version=server.STATIC.version, you={"via": "telegram"}))
        if name == "events":
            stream = sse.open_stream(lambda: miniapp._user(session, config.load()) == uid)
            if stream is None:
                raise HttpError(503, "Busy")
            return stream
    if req.method == "POST" and name == "logout":
        return miniapp.logout(session)
    if not _permission(req, name, owner):
        raise _denied()
    path = "/api/" + name
    target, match = routes.find(req.method, path)
    if not match or target.auth != "admin" or target.body != "read":
        raise _denied()
    headers = {k: v for k, v in req.headers.items() if k in
               ("content-type", "if-match", "if-none-match", "idempotency-key", "x-kaskad-lang")}
    inner = Request(req.method, path, req.query, headers, req.body, match, client_ip=req.client_ip,
                    scheme=req.scheme, listener=req.listener, local_ip=req.local_ip)
    inner.after = req.after
    try:
        response = target.handler(inner)
    except HttpError as err:
        response = routes.error_response(err)
    except KaskadError as err:
        response = routes.error_response(routes.core_error(err))
    if not isinstance(response, Response) or (response.status != 304 and
            not response.headers.get("Content-Type", "").startswith("application/json")):
        raise _denied()
    if response.status != 304 and (name == "site" or name.startswith("site/")):
        response = json_response(json.loads(response.body, object_hook=_site_fields), status=response.status)
    if response.status != 304 and name in ("rules", "rules/custom-lists", "rules/lists", "gw/policy"):
        # User-supplied source/probe URLs may embed a private path or query.
        def without_urls(obj):
            return {k: v for k, v in obj.items() if k != "url" and not k.endswith("_url")}
        response = json_response(json.loads(response.body, object_hook=without_urls), status=response.status)
    # A changed panel handler must never turn this into a redirect/cookie or
    # include the bot credential, WebView session or private panel prefix.
    prefix = api._cfg()["proxy"].get("path")
    if any(s and s.encode("utf-8") in response.body for s in (cfg.token, session, prefix)):
        raise _denied()
    headers = {k: v for k, v in response.headers.items() if k in ("Content-Type", "ETag", "Retry-After")}
    headers["Cache-Control"] = "no-store"
    return Response(response.status, response.body, headers)
