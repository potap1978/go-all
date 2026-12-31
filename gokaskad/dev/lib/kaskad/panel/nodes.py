"""Exit nodes in the web panel (SPEC-exit-node-web-manual-2026-11-12, W1–W4; NODE-W1): the window «Добавить ноду
выхода» drives an add session (kaskad.gw.nodes.web — a process of its own running ``flow.add``), the block «Ноды
выхода» lists the nodes with the functions of the CLI (flow.public, retry, delete, show_access). Every write is an
"admin" route: the login and the header X-Kaskad-Admin of the panel (routes.route), the Origin checked by the server.

    GET    /api/gw/nodes                       the nodes (flow.public) + their installation (step, progress, access)
                                               ``kaskad_v6`` — false: the nodes have IPv6 exits and this server has
                                               no IPv6 out (they never answer); null — no such exit or not asked
                                               and ``add`` — the add session going on now ({active, step, host}; no id);
                                               ``purged`` — «Удалить всё с ноды» that ended: what went, what stayed (Н-78)
    POST   /api/gw/nodes/add {host, port, auth}   a new add session -> {sid, state}; another going on — 409 busy
    POST   /api/gw/nodes/add/state {sid, since?}  the state of the session (``since`` — waits ≤ 4 s for a change)
    POST   /api/gw/nodes/add/answer {sid, step, value}   fp | key | retake | terms | confirm — the option number;
                                               what — the choice of the step «Что ставим» (web.what_opts)
    POST   /api/gw/nodes/add/password          text/plain «<sid>\\n<password>»: the body is read into a buffer here
                                               (body="stream"), the password goes to the session through its socket
                                               and the buffer is zeroed — never JSON, never a str in this process
    POST   /api/gw/nodes/add/cancel {sid} | {other: true}   «Отмена» (or the session of another window)
    POST   /api/gw/nodes/<id>/ip-check {consent:true}  iwtsy TCP probe of the managed node, plus local exit health
    POST   /api/gw/nodes/<id>/retry            «Проверить снова» (flow.retry, the service)
    POST   /api/gw/nodes/<id>/access           the entries of the panels of the products — once (no-store), and [q18]
                                               stored 3X-UI access card from 0600 secrets (admin-only, CSRF, no-store)
    DELETE /api/gw/nodes/<id>[?keep_exits=1 | ?mode=purge]   flow.delete: «Убрать из Kaskad» (its exits out of the pool
                                               and off the products unless keep_exits) | «Удалить всё с ноды» (the
                                               rollback by the service; the row says «удаляется», then goes)
    GET    /api/gw/nodes/<id>/caps             «Добавить выход» (U2): the addresses of the node and its products, asked
                                               of the node (``caps``); ``have`` — the address has an exit of the product
    POST   /api/gw/nodes/<id>/exits {product, addr[, profile]}   manage.exit_add — the key from the node straight into
                                                     the pool (profile: goAmnezia pro awg3|awg2|awg1, Н-92)
    DELETE /api/gw/nodes/<id>/exits/<exit>[?rev=N][&local=1]   manage.exit_del — on the node, then out of the pool;
                                               ``local`` — the person agreed the node is not asked
    PATCH  /api/gw/nodes/<id> {name?, tags?, docker_user_lock?}   NODE-W5 labels + [q41] opt-in DOCKER-USER UDP lock

The id of a session never goes into a URL; a foreign or a finished one — 403 ``sid``. The password is refused (409
``not_now``) until the session waits for it — after «Совпадает»; the session process checks the same itself."""

from .. import util
from ..errors import KaskadError
from ..gw.nodes import flow, iwtsy, manage, sshc, store, web
from ..i18n import tr
from . import api, routes
from . import lang as weblang
from .routes import HttpError, json_response, route

_NID = r"(?P<id>n-[0-9a-f]{8})"
_EXIT = r"(?P<exit>[A-Za-z0-9_-]{1,40})"
PW_BODY_MAX = 64 + 1 + web.PW_MAX


def _task(n):
    iid = n.get("iid") or ""
    return store.load_task(iid) if store.IID.match(iid) else None


def _row(n, snap=None, runner=None):
    """A node for the panel: flow.public + where its installation is (no key, no access, no secret). ``runner`` — the
    list asks systemd of a task gone quiet (flow.stalled): its service killed hard — the node «прервано» (an install)
    or «не убрано» (the rollback of «Удалить всё с ноды») with «Проверить снова» and «Удалить», not «ставится» for ever."""
    p = flow.public(n, snap)
    t = _task(n)
    purge = n.get("state") == "purging"              # «Удалить всё с ноды»: the rollback, not an installation
    dead = n.get("state") in flow.RUNNING and flow.stalled(t, runner)
    if dead:
        n = dict(n, state="stuck" if purge else "check_again", code="E_SERVICE_DEAD", detail={})
        p.update(state=n["state"], code=n["code"], text=flow.state_text(n))
    prog = (t or {}).get("progress") if t and t.get("step") == "wait" else None
    if purge:
        t = None
    p.update(step=t["step"] if t else None, progress=prog if isinstance(prog, dict) else None,
             access="pending" if t and t["step"] == "access" else ("lost" if t and t.get("access_lost") else None),
             running=n.get("state") in flow.RUNNING and not (t and flow.halted(t)),
             halted=bool(dead or (t and flow.halted(t))),
             addr4=n.get("addr4"), addr6=n.get("addr6"), group=n.get("group"), created=n.get("created"),
             ring=web.stage(n, t) if t else None,
             # Н-128 (round 16): how many exits the installation sets up (the task's plan; a task of before — 0)
             plan=_plan(t),
             deleting=flow.deleting(n))              # Н-110: «удаляется» in every tab, from the start of the deletion
    if n.get("state") in ("failed", "refused"):
        # A finished rollback has no step to resume. Start a new SSH check.
        p["restart"] = (not p["deleting"] and not n.get("enrolled") and not n.get("bound")
                        and (not t or t["step"] == "failed"))
    diagnostic = flow.docker_code(p["code"], n.get("detail")) or flow.install_code(p["code"], n.get("detail"))
    if diagnostic and n.get("state") == "failed":
        p["diagnostic"] = diagnostic
        # A support summary must never include the host, credentials or remote output.
        if store.IID.fullmatch(p["iid"] or ""):
            p["support"] = "%s · iid=%s\n%s" % (diagnostic, p["iid"], flow.text(p["code"], n["detail"]))
    return p


def _plan(t):
    v = (t or {}).get("plan")
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 99 else 0


def _add_view():
    st = web.active(runner=api.runner())
    if st is None:
        return None
    return {"active": True, "step": st.get("step"), "host": (st.get("opts") or {}).get("host")}


@route("GET", r"/api/gw/nodes", runs=True)          # REV-NODE-HDR: systemctl show of a task gone quiet (flow.stalled)
def nodes_list(req):
    try:
        nodes = store.load()["nodes"] if store.exists() else []
        snap = flow.health_snapshot() if nodes else None    # the health of the exits — read once for every row
        run = api.runner() if any(n.get("state") in flow.RUNNING for n in nodes) else None
        rows = [_row(n, snap, run) for n in nodes]
        # Н-78: «Удалить всё с ноды» that ended — what went and what stayed (the window that started it says it)
        purged = [flow.purged_pub(x) for x in store.purged()] if store.exists() else []
        # owner 14.11: the nodes have IPv6 exits — does this server itself go out by IPv6 (web.kaskad_v6: its own
        # kernel is asked); False — the panel and the wizard say the IPv6 level does not work. No such exit — null
        six = any(isinstance(e, dict) and e.get("family") == 6 for n in nodes for e in n.get("exits") or [])
        k6 = web.kaskad_v6(api.runner(), ttl=web.K6_TTL) if six else None
    except KaskadError as e:
        raise routes.core_error(e)
    return json_response({"ok": True, "nodes": rows, "add": _add_view(), "purged": purged, "kaskad_v6": k6})


def _session(req, b):
    """The session of the request's id (403 ``sid`` — none, foreign, malformed)."""
    st = web.read(runner=api.runner())
    if st is None or not web.owns(st, b.get("sid")):
        raise HttpError(403, tr("gw_nodes.web.err.sid"), code="sid")
    return st


def _place(req):
    """Where the window is (web.public): the panel's offers «Удалить ноду» of a record that refused; the wizard's — the
    same routes under its secret path (``req.setup``) — has no such dialog: None."""
    return "panel" if getattr(req, "setup", None) is None else None


def _state(req, st):
    return json_response({"ok": True, "state": web.public(st, _place(req))})


@route("POST", r"/api/gw/nodes/add")
def nodes_add(req):
    b = req.json()
    extra = sorted(k for k in b if k not in ("host", "port", "auth"))
    if extra:
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field=util.redact(str(extra[0]))[:24]))
    host = api._str(b, "host", required=True, max_len=253)
    port = api._port(b.get("port"), "port") or 22
    auth = b.get("auth") or "password"
    try:
        sid = web.start(api.runner(), host.strip().lower() if host else host, port, auth, weblang.current())
    except web.Busy as e:
        raise HttpError(409, str(e), code="busy", data=e.data)
    except KaskadError as e:
        raise routes.core_error(e)
    st = web.wait_change(sid, 0, 2.0, runner=api.runner())
    return json_response({"ok": True, "sid": sid, "state": web.public(st, _place(req)) if st else None})


@route("POST", r"/api/gw/nodes/add/state")
def nodes_add_state(req):
    b = req.json()
    st = _session(req, b)
    since = b.get("since")
    if isinstance(since, int) and not isinstance(since, bool) and st.get("step") not in web.FINAL:
        st = web.wait_change(b["sid"], since, 4.0, runner=api.runner()) or st
    return _state(req, st)


def _refusal(doc):
    code = doc.get("code")
    if code == "gone":
        raise HttpError(409, tr("gw_nodes.web.err.gone"), code="gone")
    if code == "too_late":
        raise HttpError(409, tr("gw_nodes.web.err.too_late"), code="too_late")
    if code == "sid":
        raise HttpError(403, tr("gw_nodes.web.err.sid"), code="sid")
    if code == "bad":
        raise HttpError(400, str(doc.get("error") or tr("gw_nodes.web.err.bad_field", field="value"))[:300], code="bad")
    raise HttpError(409, tr("gw_nodes.web.err.not_now"), code="not_now")


@route("POST", r"/api/gw/nodes/add/answer")
def nodes_add_answer(req):
    b = req.json()
    st = _session(req, b)
    step = b.get("step")
    if step not in web.ASK or step == "password":
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="step"))
    if step != st.get("step") or not st.get("waiting"):
        raise HttpError(409, tr("gw_nodes.web.err.not_now"), code="not_now", data={"step": st.get("step")})
    value = b.get("value")
    if step == "what":                               # said here before it goes (the session checks it again)
        try:
            value = dict(value) if isinstance(value, dict) else value
            web.what_opts(value, st.get("facts") or {})
        except KaskadError as e:
            raise HttpError(400, str(e), code="bad")
    doc = web.send({"op": "answer", "sid": b["sid"], "step": step, "value": value})
    if not doc.get("ok"):
        _refusal(doc)
    return _state(req, web.wait_change(b["sid"], st.get("updated") or 0, 2.0, runner=api.runner()) or st)


def _read_body(req):
    """The streamed body into one buffer (≤ PW_BODY_MAX) -> (buffer, length)."""
    buf = bytearray(PW_BODY_MAX)
    mv = memoryview(buf)
    n = 0
    try:
        while n < req.length:
            got = req.rfile.readinto1(mv[n:req.length], 10)
            if not got:
                break
            n += got
    except BaseException:
        mv.release()
        web._zero(buf)
        raise
    mv.release()
    return buf, n


@route("POST", r"/api/gw/nodes/add/password", body="stream", body_max=PW_BODY_MAX)
def nodes_add_password(req):
    """The root password of the step «Подключение» (W3): read into a buffer, sent through the session's socket, the
    buffer zeroed whatever happened. Before «Совпадает» — 409 ``password_first`` and nothing sent."""
    buf, n = _read_body(req)
    try:
        i = bytes(buf[:min(n, 80)]).find(b"\n")
        sid = bytes(buf[:i]).decode("ascii", "replace") if i > 0 else ""
        st = web.read(runner=api.runner())
        if st is None or not web.owns(st, sid):
            raise HttpError(403, tr("gw_nodes.web.err.sid"), code="sid")
        if st.get("step") != "password" or not st.get("waiting"):
            raise HttpError(409, tr("gw_nodes.web.err.password_first"), code="password_first",
                            data={"step": st.get("step")})
        mv = memoryview(buf)
        try:
            doc = web.send({"op": "password", "sid": sid}, payload=mv[i + 1:n])
        finally:
            mv.release()
        if not doc.get("ok"):
            if doc.get("code") == "not_now":
                raise HttpError(409, tr("gw_nodes.web.err.password_first"), code="password_first")
            _refusal(doc)
    finally:
        web._zero(buf)
    return _state(req, web.wait_change(sid, st.get("updated") or 0, 2.0, runner=api.runner()) or st)


@route("POST", r"/api/gw/nodes/add/cancel")
def nodes_add_cancel(req):
    b = req.json()
    other = b.get("other") is True
    if other:
        st = web.active(runner=api.runner())
        if st is None:
            return json_response({"ok": True, "state": None})
        doc = web.send({"op": "cancel", "force": True})
    else:
        st = _session(req, b)
        if st.get("step") in web.FINAL:
            return _state(req, st)
        doc = web.send({"op": "cancel", "sid": b.get("sid")})
    if not doc.get("ok") and doc.get("code") != "gone":
        _refusal(doc)
    end = web.wait_end(10.0, runner=api.runner()) or st                  # the undo of flow.add (_abort) — usually seconds
    return json_response({"ok": True, "state": web.public(end, _place(req)) if not other else None})


def _node(req):
    try:
        return store.must(store.load(), req.match.group("id"))
    except KaskadError as e:
        raise HttpError(404, str(e), code="gone", data={"gone": True})


def _ip_target(n):
    if (not n.get("bound") or not n.get("addr4") or not manage.managed(n)
            or n.get("state") in flow.RUNNING or n.get("state") in ("failed", "refused") or flow.deleting(n)):
        raise HttpError(409, tr("gw_nodes.web.err.not_now"), code="not_now")
    return n["addr4"], n["port"], n["id"], n.get("iid")


@route("POST", r"/api/gw/nodes/%s/ip-check" % _NID)
def node_ip_check(req):
    """Only the stored address and port. No credentials, no change to routes or billing."""
    data = req.json()
    if not isinstance(data, dict) or set(data) != {"consent"} or data["consent"] is not True:
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="consent"), code="bad")
    target = _ip_target(_node(req))
    host, port, nid, iid = target
    result = iwtsy.check(host, port, consent=True, node_id=(nid, iid))
    n = _node(req)
    if _ip_target(n) != target:
        raise HttpError(409, tr("gw_nodes.web.err.not_now"), code="not_now")
    # Other IPv4s and IPv6 on the same VPS must not affect the recommendation.
    exits = [e for e in n.get("exits") or [] if e.get("addr") == host or
             (not e.get("addr") and e.get("family") == 4)]
    return json_response({"ok": True, "result": result, "live": flow.live_of(dict(n, exits=exits))})


@route("POST", r"/api/gw/nodes/%s/retry" % _NID)
def node_retry(req):
    _node(req)
    n = _do(flow.retry, req.match.group("id"), runner=api.runner())
    m = store.get(store.load(), n["id"])
    if m is None:                                 # «Удалить всё с ноды» repeated to its end: the node is gone
        note = store.purged(n["id"])
        return json_response({"ok": True, "node": None, "purged": True,
                              "end": flow.purged_pub(note) if note else None})
    return json_response({"ok": True, "node": _row(m)})


def _do(fn, *args, **kw):
    """A change of a node through the core: a refusal of the node (flow.NodeError) — 409 with its code (К10) and our
    words (the cause: the way in, the product, its version — Н-67); other errors as everywhere."""
    try:
        return fn(*args, **kw)
    except flow.NodeError as e:
        raise HttpError(409, str(e), code=e.ncode, data={"detail": web._detail(e.detail)})
    except KaskadError as e:
        raise routes.core_error(e)
    finally:
        api._changed()


@route("DELETE", r"/api/gw/nodes/%s" % _NID)
@api.answer_first
def node_del(req):
    _node(req)
    keep = (req.query.get("keep_exits") or "") in ("1", "true", "yes")
    mode = req.query.get("mode") or "kaskad"
    if mode not in ("kaskad", "purge") or (mode == "purge" and keep):
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="mode"), code="bad")
    # Н-121: the record says «удаляется» first — the streams of the panel are woken right then (``marked``), so every
    # other tab re-reads the nodes at once, not when the first exit has left the pool
    res = _do(flow.delete, req.match.group("id"), keep_exits=keep, purge=mode == "purge", runner=api.runner(),
              marked=api._changed)
    out = {"ok": True, "node": res["node"], "exits_removed": res["exits_removed"], "manual": res["manual"],
           "purging": bool(res.get("purging"))}
    n = store.get(store.load(), res["node"]) if res.get("purging") else None
    if n is not None:
        out["row"] = _row(n)
    return json_response(out)


@route("GET", r"/api/gw/nodes/%s/caps" % _NID, runs=True)      # ssh to the node: a foreign page — 403
def node_caps(req):
    """The choice of «Добавить выход»: what the node says now (``caps``), never a key."""
    n = _node(req)

    def ask():
        sess = flow.kaskad_session(n)
        try:
            return manage.caps(sess)
        finally:
            sess.close()
    if not manage.managed(n):
        raise HttpError(409, flow.text("E_NOT_MANAGED"), code="E_NOT_MANAGED")
    c = _do(ask)
    manage._refresh(n, c)
    n = _node(req)
    names = set(e.get("name") for e in n.get("exits") or [])
    prods = [p["id"] for p in n.get("products") or [] if p.get("id") in manage.KIND]
    # Н-92: goAmnezia pro — its profiles the node is known to have on (the choice of the window); «have» — by the key
    # «product» (the default profile) and «goamnezia:<profile>» (an exit of that profile on the address is there)
    profs = manage.profiles_of(n) if "goamnezia" in prods else []

    def have(a):
        out = dict((p, manage.name_of(n, p, a["family"], a["addr"], manage.default_profile(n, p)) in names)
                   for p in prods)
        out.update(("goamnezia:" + x, manage.name_of(n, "goamnezia", a["family"], a["addr"], x) in names)
                   for x in profs)
        return out
    addrs = [{"family": a["family"], "addr": a["addr"], "have": have(a)} for a in manage.addrs_of(n)]
    return json_response({"ok": True, "addrs": addrs,
                          "products": [dict({"id": p, "version": (c["products"].get(p) or {}).get("version"),
                                             "can": "key-user-add" in (c["products"].get(p) or {}).get("caps", [])},
                                            **({"profiles": profs} if p == "goamnezia" else {}))
                                       for p in prods]})


@route("POST", r"/api/gw/nodes/%s/exits" % _NID)
@api.answer_first
def node_exit_add(req):
    b = req.json()
    extra = sorted(k for k in b if k not in ("product", "addr", "profile"))
    if extra:
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field=util.redact(str(extra[0]))[:24]))
    product = b.get("product")
    if product not in manage.KIND:
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="product"), code="bad")
    addr = api._str(b, "addr", required=True, max_len=45)
    profile = b.get("profile")                       # Н-92: goAmnezia pro only, one of its profiles; none — the first
    if profile is not None and (product != "goamnezia" or profile not in manage.PROFILES):
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="profile"), code="bad")
    _node(req)
    res = _do(manage.exit_add, req.match.group("id"), product, addr, profile)
    return json_response({"ok": True, "exit": res["exit"], "existed": res["existed"], "legs": res["legs"],
                          "node": _row(store.must(store.load(), res["node"]))})


@route("DELETE", r"/api/gw/nodes/%s/exits/%s" % (_NID, _EXIT))
@api.answer_first
def node_exit_del(req):
    _node(req)
    local = (req.query.get("local") or "") in ("1", "true", "yes")
    rev = req.query.get("rev")
    if rev is not None and not str(rev).isdigit():
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="rev"), code="bad")
    res = _do(manage.exit_del, req.match.group("id"), req.match.group("exit"), local=local,
              rev=int(rev) if rev is not None else None)
    m = store.get(store.load(), res["node"])
    return json_response({"ok": True, "exit": res["exit"], "id": res["id"], "on_node": res["on_node"],
                          "node": _row(m) if m is not None else None})


TAGS_IN_MAX = 32                                    # a list longer than this is no list of tags (store refuses > 5)


@route("PATCH", r"/api/gw/nodes/%s" % _NID)
def node_label(req):
    """NODE-W5 «Переименовать» / «Теги» + [q41] opt-in DOCKER-USER UDP port protection toggle."""
    b = req.json()
    extra = sorted(k for k in b if k not in ("name", "tags", "docker_user_lock"))
    if extra or not b:
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field=util.redact(str(extra[0]))[:24] if extra else "name"),
                        code="bad")
    kw = {}
    if "name" in b:
        if b["name"] is not None and not isinstance(b["name"], str):
            raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="name"), code="bad")
        kw["name"] = b["name"]
    if "tags" in b:
        tags = b["tags"]
        if tags is not None and (not isinstance(tags, list) or len(tags) > TAGS_IN_MAX
                                 or not all(isinstance(x, str) for x in tags)):
            raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="tags"), code="bad")
        kw["tags"] = tags
    has_lock = "docker_user_lock" in b
    if has_lock and not isinstance(b["docker_user_lock"], bool):
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="docker_user_lock"), code="bad")
    nid = req.match.group("id")
    n = _node(req)
    if kw:
        try:
            n = store.set_label(nid, **kw)          # the refusals in the language of the page (tr)
        except KaskadError as e:
            raise routes.core_error(e)
        finally:
            if not has_lock:
                api._changed()
        if n is None:
            raise HttpError(404, tr("gw_nodes.err.no_node", ref=nid), code="gone", data={"gone": True})
    lock_res = None
    if has_lock:
        lock_res = _do(manage.set_docker_user_lock, nid, b["docker_user_lock"])
        n = store.get(store.load(), nid)
        if n is None:
            raise HttpError(404, tr("gw_nodes.err.no_node", ref=nid), code="gone", data={"gone": True})
    out = {"ok": True, "node": _row(n)}
    if lock_res is not None:
        out["docker_user"] = lock_res
    return json_response(out)


class _Shown(flow.Ui):
    def __init__(self):
        self.lines = []
        self.called = False

    def show_secret(self, lines):
        self.called = True
        self.lines.extend(lines)


def _xui_line(xui):
    return tr("gw_nodes.ui.access", product="3X-UI", url=xui["url"], login=xui["username"], password=xui["password"])


@route("POST", r"/api/gw/nodes/%s/access" % _NID)
def node_access(req):
    """«Показать доступ» — once (flow.show_access: then install-ack) + [q18] stored 3X-UI access card;
    admin-only, CSRF-protected, Cache-Control: no-store, never journaled."""
    b = req.json()
    extra = sorted(k for k in b if k not in ("kind",))
    if extra:
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field=util.redact(str(extra[0]))[:24]), code="bad")
    kind = b.get("kind")
    if kind not in (None, "xui", "all"):
        raise HttpError(400, tr("gw_nodes.web.err.bad_field", field="kind"), code="bad")
    n = _node(req)
    if kind == "xui":
        xui = store.get_xui_access(n["id"])
        return json_response({"ok": True, "shown": bool(xui), "has_xui": bool(xui), "xui": xui,
                              "lines": [_xui_line(xui)] if xui else [], "lost": False})
    t = _task(n)
    if t is None or t.get("step") != "access":
        xui = store.get_xui_access(n["id"])
        if xui is not None:
            return json_response({"ok": True, "shown": True, "has_xui": True, "xui": xui,
                                  "lines": [_xui_line(xui)], "lost": False})
        return json_response({"ok": True, "shown": False, "has_xui": False, "xui": None, "lines": [],
                              "lost": bool(t and t.get("access_lost"))})
    ui = _Shown()
    try:
        shown = flow.show_access(t["iid"], ui)
    except flow.NodeError as e:
        if ui.called:
            shown = True
        else:
            raise HttpError(409, str(e), code=e.ncode)
    except sshc.SshError as e:
        if ui.called:
            shown = True
        else:
            raise HttpError(409, flow.text(e.code), code=e.code)
    except KaskadError as e:
        raise routes.core_error(e)
    finally:
        api._changed()
    xui = store.get_xui_access(n["id"])
    return json_response({"ok": True, "shown": bool(shown), "has_xui": bool(xui), "xui": xui, "lines": ui.lines})
