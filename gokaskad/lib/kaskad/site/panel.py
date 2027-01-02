"""Routes of the web panel for the domain and its certificate (docs/k3/SPEC-wave4.md §4.1) — imported by the server
through ``kaskad.panel.MODULES``; every route is the admin's, changes need ``X-Kaskad-Admin: 1``:

    GET    /api/site            STATUS
    PUT    /api/site/domain     {"domain": "vpn.example.com"}          -> {ok, site: STATUS, dns: DNS, affected}
    DELETE /api/site/domain                                            -> {ok, site: STATUS, affected, kept}
    POST   /api/site/dns        {"wait": 0..300}                       -> DNS (synchronous: up to 5 minutes)
    PUT    /api/site/email      {"email": "a@b.c" | ""}                -> {ok, email}
    POST   /api/site/cert       {"staging": false}                     -> {ok, issued, kept, cert, warnings} (long:
                                                                          apt and certbot — the client waits 10 min)
    POST   /api/site/cert/renew                                        -> {ok, renewed, cert}
    PUT    /api/site/use        {"kind": "sstp"|"ocserv", "on": bool, "dry_run": bool}  -> {ok, use, affected}
    PUT    /api/site/mode       {"mode": "site"|"domain", "template"?: id|"random"}
    GET    /api/site/templates?category&query&page  -> items with «health»: {state, text} from the cache, no network
                                                          (null — not checked or too old); GET /api/site/categories
    POST   /api/site/templates/check {"ids": [id, …]} (≤ 25: the visible page) -> {ok, items: {id: {state, text}}}
                                     — is each template still there (site.tplhealth: git ls-remote and the preview,
                                     8 at once, ≤ 40 s): alive | gone | no_preview | unknown; unknown ids — unknown
    POST   /api/site/template   {"id": id|"random"}; GET /api/site/panel-url; POST /api/site/panel-path/rotate
    POST   /api/site/check
    GET    /api/site/shared443                    -> sni443.status (nginx asked while off: no_stream, the packages)
    PUT    /api/site/shared443  {"on": bool, "yes"?: true, "ver"}  -> {ok, changed, …, status} (SPEC-TT §6.2, step С3):
                                     on without ``yes`` — 409 ``need: "confirm"`` with the price (off too while
                                     TrustTunnel is «на 443»: ``data.off``); a layout that cannot
                                     share 443 — 409 ``site_on_443`` | ``busy_443`` | ``bad_name`` | ``no_stream`` |
                                     ``no_client_ip`` | ``nothing``; another transition running — 409 ``busy``;
                                     ``ver`` not the one of the state now — 409 ``stale``; a failure after the snapshot
                                     — 500 with ``data.restored``

The answers are the JSON of ``kaskadctl site … --json`` (kaskad.site.ops). A refusal of the issue or the renewal is
HTTP 409 with ``{"ok": false, "reason", "text", "retry_after"?, "error", "code"}``; other errors —
``{"ok": false, "error", "code"}`` with 400 (arguments), 409 (busy, conflict), 500.
"""

from .. import errors, snapshot
from ..i18n import tr
from ..panel.routes import HttpError, Response, json_response, route
from . import github_src, ops


def _runner():
    from ..panel import api
    return api.runner()


def _needs_key_response(e):
    data = getattr(e, "data", None)
    if not (isinstance(data, dict) and data.get("needs_key")):
        return None
    reason = data.get("reason") or "nokey"
    body = dict(
        data,
        ok=False,
        error=str(e),
        code=errors.CONFLICT,
        needs_key=True,
        reason=reason,
        data=dict(data),
    )
    return json_response(body, status=409)


def _http_error(e):
    code = getattr(e, "code", errors.ERROR)
    data = getattr(e, "data", None) or None
    if isinstance(data, dict) and data.get("needs_key"):
        return HttpError(409, str(e), code=errors.CONFLICT, data=dict(data))
    status = {errors.USAGE: 400, errors.CONFLICT: 409, errors.LOCKED: 409, errors.UNSUPPORTED: 409}.get(code, 500)
    return HttpError(status, str(e), code=code, data=data)


def _refusal(e):
    body = dict(e.doc, error=e.doc["text"], code=e.code)
    return json_response(body, status=409)


def _bool(body, key, default=False):
    v = body.get(key, default)
    if not isinstance(v, bool):
        raise HttpError(400, tr("site.panel.bool", field=key), code=errors.USAGE)
    return v


def _call(fn, *a, **kw):
    try:
        res = fn(*a, **kw)
    except ops.Refusal as e:
        return _refusal(e)
    except errors.KaskadError as e:
        nk = _needs_key_response(e)
        if nk is not None:
            return nk
        raise _http_error(e)
    snapshot.bump()
    return json_response(res)


@route("GET", r"/api/site", runs=True)                # ss, iptables, systemctl is-active nginx, nginx -v
def get_site(req):
    try:
        return json_response(ops.status(_runner()))
    except errors.KaskadError as e:
        raise _http_error(e)


@route("PUT", r"/api/site/domain")
def put_domain(req):
    body = req.json()
    name = body.get("domain")
    if not isinstance(name, str) or not name.strip():
        raise HttpError(400, tr("site.panel.domain"), code=errors.USAGE)
    return _call(ops.set_domain, _runner(), name)


@route("DELETE", r"/api/site/domain")
def delete_domain(req):
    try:
        body = req.json() or {}
    except (HttpError, ValueError):
        body = {}
    body = body if isinstance(body, dict) else {}
    return _call(ops.clear, _runner(), way_in=True, yes=_bool(body, "yes"), vless_site=_vless_site(body))


def _vless_site(body):
    """``vless_site`` of the body (§3.6 need_pick): a host name of the cover, or None."""
    v = body.get("vless_site")
    if v is None:
        return None
    if not isinstance(v, str) or not v.strip() or len(v) > 253:
        raise HttpError(400, tr("site.panel.template", field="vless_site"), code=errors.USAGE)
    return v.strip()


@route("POST", r"/api/site/dns")
def post_dns(req):
    body = req.json()
    wait = body.get("wait", 0)
    if isinstance(wait, bool) or not isinstance(wait, int) or not 0 <= wait <= ops.WAIT_MAX:
        raise HttpError(400, tr("site.panel.wait", max=ops.WAIT_MAX), code=errors.USAGE)
    return _call(ops.check_dns, _runner(), wait)


@route("PUT", r"/api/site/email")
def put_email(req):
    body = req.json()
    email = body.get("email")
    if email is not None and not isinstance(email, str):
        raise HttpError(400, tr("site.panel.email"), code=errors.USAGE)
    return _call(ops.set_email, _runner(), (email or "").strip() or None)


@route("PUT", r"/api/site/www")
def put_www(req):
    body = req.json()
    if not isinstance(body.get("on"), bool):
        raise HttpError(400, tr("site.panel.bool", field="on"), code=errors.USAGE)
    return _call(ops.set_www_redirect, _runner(), body["on"])


@route("PUT", r"/api/site/secondary-domain")
def put_secondary_domain(req):
    body = req.json()
    dom = body.get("domain", "")
    if dom is not None and not isinstance(dom, str):
        raise HttpError(400, tr("site.panel.domain"), code=errors.USAGE)
    return _call(ops.set_secondary_domain, _runner(), (dom or "").strip())


@route("POST", r"/api/site/cert")
def post_cert(req):
    body = req.json()
    return _call(ops.issue, _runner(), staging=_bool(body, "staging"))


@route("POST", r"/api/site/cert/renew")
def post_renew(req):
    return _call(ops.renew, _runner())


@route("PUT", r"/api/site/use")
def put_use(req):
    body = req.json()
    kind = body.get("kind")
    if kind not in ("sstp", "ocserv"):
        raise HttpError(400, tr("site.panel.kind"), code=errors.USAGE)
    if not isinstance(body.get("on"), bool):
        raise HttpError(400, tr("site.panel.bool", field="on"), code=errors.USAGE)
    return _call(ops.use, _runner(), kind, body["on"], dry_run=_bool(body, "dry_run"))


def _template_id(body):
    got = body.get("id", "random")
    if got == "random":
        return None
    if not isinstance(got, str) or not got:
        raise HttpError(400, tr("site.panel.template", field="id"), code=errors.USAGE)
    return got


@route("PUT", r"/api/site/mode")
def put_mode(req):
    body = req.json()
    got = body.get("mode")
    if got not in ("site", "domain"):
        raise HttpError(400, tr("site.panel.mode"), code=errors.USAGE)
    tid = None
    if got == "site" and "template" in body:
        tid = None if body["template"] == "random" else body["template"]
        if not isinstance(tid, str) and tid is not None:
            raise HttpError(400, tr("site.panel.template", field="template"), code=errors.USAGE)
    from ..rules.panel import who
    # the price of new VLESS links is decided by the core (SPEC-vless-tls-default §3.6/§3.7, З-3): 409 «vless_change»
    # with data.text — the panel shows the dialog «кому выдать заново» and sends the same request with "yes": true
    csha = body.get("confirm_sha")
    if csha is not None and not isinstance(csha, str):
        raise HttpError(400, tr("site.guard.need_pinned_sha"), code=errors.USAGE)
    return _call(ops.mode, _runner(), got, template_id=tid, yes=_bool(body, "yes"), vless_site=_vless_site(body),
                 via="panel", who=who(), confirm_sha=csha)


@route("GET", r"/api/site/categories", runs=True)
def get_categories(req):
    try:
        from . import templates
        templates.prepare(_runner())
        return json_response(dict(templates.catalog(), ok=True))
    except errors.KaskadError as e:
        nk = _needs_key_response(e)
        if nk is not None:
            return nk
        raise _http_error(e)


@route("GET", r"/api/site/templates", runs=True)
def get_templates(req):
    try:
        from . import templates
        page = int(req.query.get("page", "1"))
    except (TypeError, ValueError):
        raise HttpError(400, tr("site.panel.page"), code=errors.USAGE)
    raw_live = str(req.query.get("live", "1")).strip().lower()
    live = raw_live not in ("0", "false", "no")
    force = str(req.query.get("force", "")).lower() in ("1", "true", "yes")
    try:
        templates.prepare(_runner())
        if live:
            res = templates.search_live(_runner(), req.query.get("category"), req.query.get("query"), page, force=force)
            return json_response(dict(res, ok=True))
        res = templates.search(req.query.get("category"), req.query.get("query"), page)
    except errors.KaskadError as e:
        nk = _needs_key_response(e)
        if nk is not None:
            return nk
        raise _http_error(e)
    from . import tplhealth
    health = tplhealth.cached([it["id"] for it in res["items"]])
    for it in res["items"]:
        it["health"] = health.get(it["id"])
    return json_response(dict(res, ok=True))


@route("POST", r"/api/site/templates/check")
def post_templates_check(req):
    from . import templates, tplhealth
    ids = req.json().get("ids")
    if not isinstance(ids, list) or not all(isinstance(x, str) and x for x in ids):
        raise HttpError(400, tr("site.panel.ids"), code=errors.USAGE)
    if len(ids) > tplhealth.MAX_IDS:
        raise HttpError(400, tr("site.panel.ids_max", max=tplhealth.MAX_IDS), code=errors.USAGE)
    try:
        templates.prepare(_runner())
        return json_response({"ok": True, "items": tplhealth.check(_runner(), ids)})
    except errors.KaskadError as e:
        nk = _needs_key_response(e)
        if nk is not None:
            return nk
        raise _http_error(e)


@route("POST", r"/api/site/template")
def post_template(req):
    body = req.json()
    csha = body.get("confirm_sha")
    if csha is not None and not isinstance(csha, str):
        raise HttpError(400, tr("site.guard.need_pinned_sha"), code=errors.USAGE)
    tid = _template_id(body)
    if csha:
        return _call(ops.template_set, _runner(), tid, confirm_sha=csha)
    return _call(ops.template_set, _runner(), tid)


@route("GET", r"/api/site/panel-url")
def get_panel_url(req):
    try:
        return json_response(ops.panel_url(show=True))
    except errors.KaskadError as e:
        raise _http_error(e)


@route("POST", r"/api/site/panel-path/rotate")
def post_panel_path_rotate(req):
    def go(runner):
        res = dict(ops.rotate_panel_path(runner))
        res["here"] = _here_url(req.listener)
        return res
    return _call(go, _runner())


def _here_url(listener):
    """3.3.7.5: the full new address of the panel for the way this tab came — the old secret dies with the tab (on
    the domain and on the port alike), and the old path can no longer ask for it. The domain's for the listener of
    nginx, the open mode's for the port (the backup entry stays the backup entry: a broken domain is not forced on
    it), None through the SSH tunnel (the tab keeps working). Only an admin's call gets here (the full address is
    his «Показать полностью» anyway)."""
    try:
        got = ops.panel_url(show=True)
    except errors.KaskadError:
        return None
    if listener == "proxy":
        return got["url"] if got["kind"] == "domain" else None
    if listener == "public":
        return got["fallback"] if got["kind"] == "domain" else got["url"]
    return None


@route("POST", r"/api/site/check")
def post_check(req):
    return _call(ops.check, _runner())


# ── custom decoy site staging, 3-layer scanner & sandbox preview ([q35]/[q37]) ──

def _read_stream_body(req, max_bytes):
    if req.rfile is None:
        raw = bytes(req.body or b"")
        if len(raw) > max_bytes:
            raise HttpError(413, tr("site.guard.archive_too_big", mb=max_bytes // (1024 * 1024)), code=errors.USAGE)
        return raw
    if hasattr(req.rfile, "readinto1"):
        buf = bytearray()
        scratch = bytearray(65536)
        mv = memoryview(scratch)
        while getattr(req.rfile, "left", 1) > 0:
            n = req.rfile.readinto1(mv, timeout=30)
            if not n:
                break
            if len(buf) + n > max_bytes:
                raise HttpError(413, tr("site.guard.archive_too_big", mb=max_bytes // (1024 * 1024)), code=errors.USAGE)
            buf.extend(mv[:n])
        return bytes(buf)
    buf = bytearray()
    while True:
        chunk = req.rfile.read(65536)
        if not chunk:
            break
        if len(buf) + len(chunk) > max_bytes:
            raise HttpError(413, tr("site.guard.archive_too_big", mb=max_bytes // (1024 * 1024)), code=errors.USAGE)
        buf.extend(chunk)
    return bytes(buf)


@route("GET", r"/api/site/staging")
def get_staging(req):
    try:
        return json_response(ops.staging_status())
    except errors.KaskadError as e:
        raise _http_error(e)


@route("POST", r"/api/site/staging/github")
def post_staging_github(req):
    body = req.json()
    url = body.get("url", "")
    tid = body.get("template_id")
    csha = body.get("commit_sha")
    if url is not None and not isinstance(url, str):
        raise HttpError(400, tr("site.guard.bad_url"), code=errors.USAGE)
    if tid is not None and not isinstance(tid, str):
        raise HttpError(400, tr("site.panel.template", field="template_id"), code=errors.USAGE)
    if csha is not None and not isinstance(csha, str):
        raise HttpError(400, tr("site.guard.need_pinned_sha"), code=errors.USAGE)
    return _call(ops.stage_github, _runner(), (url or "").strip(), commit_sha=csha, template_id=tid)


@route("POST", r"/api/site/staging/zip", body="stream", body_max=github_src.MAX_ARCHIVE_BYTES)
def post_staging_zip(req):
    raw = _read_stream_body(req, github_src.MAX_ARCHIVE_BYTES)
    fname = req.query.get("name") or req.headers.get("x-file-name") or "site.zip"
    return _call(ops.stage_zip, raw, filename=fname)


@route("DELETE", r"/api/site/staging")
def delete_staging(req):
    return _call(ops.clear_staging)


def _serve_staging_preview(rel):
    try:
        data, ctype = github_src.read_staged_file(rel)
    except FileNotFoundError:
        raise HttpError(404, tr("site.guard.preview_not_found"), code=errors.USAGE)
    except errors.KaskadError as e:
        raise _http_error(e)
    return Response(200, data, headers={
        "Content-Type": ctype,
        "Content-Security-Policy": github_src.PREVIEW_CSP,
        "Cross-Origin-Resource-Policy": "cross-origin",
        "X-Frame-Options": "SAMEORIGIN",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    })


@route("GET", r"/api/site/staging/preview/([A-Za-z0-9_-]{16,128})/(.+)", auth="public")
def get_staging_preview_token_file(req):
    ptok = req.match.group(1) if req.match else ""
    rel = req.match.group(2) if req.match else "index.html"
    if not github_src.verify_preview_token(ptok):
        raise HttpError(404, tr("site.guard.preview_not_found"), code=errors.USAGE)
    return _serve_staging_preview(rel or "index.html")


@route("GET", r"/api/site/staging/preview")
def get_staging_preview_root(req):
    return _serve_staging_preview("index.html")


@route("GET", r"/api/site/staging/preview/.*")
def get_staging_preview_file(req):
    prefix = "/api/site/staging/preview/"
    rel = req.path[len(prefix):] if req.path.startswith(prefix) else "index.html"
    return _serve_staging_preview(rel or "index.html")


@route("POST", r"/api/site/staging/apply")
def post_staging_apply(req):
    body = req.json()
    csha = body.get("confirm_sha")
    if not isinstance(csha, str) or not csha.strip():
        raise HttpError(400, tr("site.guard.need_pinned_sha"), code=errors.USAGE)
    from ..rules.panel import who
    return _call(ops.promote_staging, _runner(), csha.strip(),
                 activate=_bool(body, "activate", False),
                 yes=_bool(body, "yes", False),
                 vless_site=_vless_site(body),
                 via="panel", who=who())


@route("POST", r"/api/site/rollback")
def post_site_rollback(req):
    return _call(ops.rollback_site, _runner())


# ── the shared 443 (gw/sni443.py; SPEC-TT §5.3, §6.2, step С3) ─────────────────

SHARED443_KEYS = ("on", "yes", "ver")


@route("GET", r"/api/site/shared443", runs=True)     # nginx -V (while off), systemctl is-active, ss
def get_shared443(req):
    from ..gw import sni443
    try:
        return json_response(dict(sni443.status(_runner(), stream=True), ok=True))
    except errors.KaskadError as e:
        raise _http_error(e)


@route("PUT", r"/api/site/shared443")
def put_shared443(req):
    """Switch the shared 443 on (an action of a person, with its price first) or off (with its price first too while
    TrustTunnel answers «на 443» through it — its links change). The switching on never comes from the CLI, the bot
    or MCP (Р-13): only here."""
    from .. import state as _state
    from ..gw import sni443
    body = req.json()
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool) or set(body) - set(SHARED443_KEYS):
        raise HttpError(400, tr("gw_sni443.err.body"), code=errors.USAGE)
    yes = _bool(body, "yes")
    want = body.get("ver")
    if not isinstance(want, str) or not 0 < len(want) <= 64:
        raise HttpError(400, tr("gw_sni443.err.ver"), code=errors.USAGE)
    runner = _runner()
    try:
        cur = sni443.ver()
        if want != cur:
            raise HttpError(409, tr("gw_sni443.err.stale"), code=errors.CONFLICT,
                            data={"need": "stale", "kind": "sni443", "ver": cur})
        if body["on"]:
            res = sni443.on(runner, yes=yes, via="panel")
        else:
            price = "" if yes else sni443.off_price(_state.load())
            if price:                                   # TrustTunnel «на 443»: its links change — the price first (З-2)
                raise errors.ConflictError(price, data={"need": "confirm", "kind": "sni443", "off": True})
            res = sni443.leave(runner, via="panel")
            if not res.get("ok"):
                raise errors.KaskadError(res.get("text") or tr("gw_sni443.err.off", errors="?"),
                                         data={"need": "failed", "kind": "sni443", "errors": res.get("errors") or []})
    except errors.ConflictError as e:                  # the price or a refusal: nothing changed
        raise _http_error(e)
    except errors.KaskadError as e:
        snapshot.bump()                                 # a failed switching on went back by its snapshot: re-read too
        raise _http_error(e)
    snapshot.bump()
    return json_response(dict(res, ok=True, status=sni443.status(runner)))

