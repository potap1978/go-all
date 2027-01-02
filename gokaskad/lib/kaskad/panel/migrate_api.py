"""Panel HTTP API for 1-Button SSH Auto-Migration (Wave 2 Stream 2D, [q03]).

Endpoints (all require admin session, Origin / Sec-Fetch-Site validation, CSRF header ``X-Kaskad-Admin: 1`` on POST,
and return ``Cache-Control: no-store, max-age=0``):
  POST /api/backup/ssh-migrate/preflight   {host, port?, password?, ssh_key?}
  POST /api/backup/ssh-migrate/start       {host, port?, password?, ssh_key?, include_metrics?, include_ai_memory?, finalize_immediately?}
  GET  /api/backup/ssh-migrate/status
  GET  /api/backup/ssh-migrate/logs        ?since=<seq>&limit=<n>
  POST /api/backup/ssh-migrate/cancel      {wait_s?}
  POST /api/backup/ssh-migrate/finalize    {password?, ssh_key?}
  POST /api/migrate/dns-check              {target_ip?, new_ip?, domain?}
  POST /api/backup/ssh-migrate/dns-check   {target_ip?, new_ip?, domain?}

Coordinator imports this module in ``panel/server.py`` at merge (same pattern as ``forwards_api.py`` and ``nodes.py``).
"""

import ipaddress
import socket
import time

from .. import state
from ..errors import KaskadError
from ..i18n import tr
from ..migrate import ssh_auto
from ..site import dns as site_dns
from ..site import model as site_model
from . import routes
from .routes import HttpError, error_response, json_response, route

NO_STORE_HEADERS = {
    "Cache-Control": "no-store, max-age=0",
    "Pragma": "no-cache",
}

PREFLIGHT_FIELDS = ("host", "port", "password", "ssh_key")
START_FIELDS = ("host", "port", "password", "ssh_key", "include_metrics", "include_ai_memory", "finalize_immediately")
CANCEL_FIELDS = ("wait_s",)
FINALIZE_FIELDS = ("password", "ssh_key")
DNS_CHECK_FIELDS = ("target_ip", "new_ip", "domain")


def _no_store_json(doc, status=200):
    return json_response(doc, status=status, headers=dict(NO_STORE_HEADERS))


def enforce_security(req, require_csrf=True):
    """Defense-in-depth check of admin session, Origin / Sec-Fetch-Site, and X-Kaskad-Admin CSRF header."""
    if getattr(req, "session", None) is None:
        raise HttpError(401, tr("panel.server.loginRequired"), data={"auth": "required"})
    headers = getattr(req, "headers", None) or {}
    scheme = (getattr(req, "scheme", None) or "http").lower()
    host = (headers.get("host") or "").strip().lower()
    origin = (headers.get("origin") or "").strip()
    if origin:
        if origin.lower() == "null" or (host and origin.lower() != "%s://%s" % (scheme, host)):
            raise HttpError(403, tr("panel.server.foreignOrigin"))
    sfs = (headers.get("sec-fetch-site") or "").strip().lower()
    if sfs and sfs not in ("same-origin", "none"):
        raise HttpError(403, tr("panel.server.foreignOrigin"))
    if require_csrf and (headers.get("x-kaskad-admin") or "").strip() != "1":
        raise HttpError(403, tr("panel.server.noAdminHeader"))


def _runner():
    try:
        from . import api
        return api.runner()
    except Exception:
        from .. import sysrun
        return sysrun.default_runner()


def _notify_changed():
    try:
        from . import api
        api._changed()
    except Exception:
        pass


def _check_fields(body, allowed):
    if not isinstance(body, dict):
        raise HttpError(400, tr("backup.mig.err.bad_field", field="body"))
    for k in body:
        if k not in allowed:
            raise HttpError(400, tr("backup.mig.err.bad_field", field=str(k)[:40]))


def _req_str(body, key, required=False, max_len=256):
    val = body.get(key)
    if val is None or val == "":
        if required:
            raise HttpError(400, tr("backup.mig.err.bad_field", field=key))
        return None
    if isinstance(val, bool) or not isinstance(val, str):
        raise HttpError(400, tr("backup.mig.err.bad_field", field=key))
    if len(val) > max_len or "\x00" in val:
        raise HttpError(400, tr("backup.mig.err.bad_field", field=key))
    return val


def _opt_bool(body, key, default=True):
    if key not in body or body[key] is None:
        return default
    val = body[key]
    if not isinstance(val, bool):
        raise HttpError(400, tr("backup.mig.err.bad_field", field=key))
    return val


@route("POST", r"/api/backup/ssh-migrate/preflight", auth="admin", csrf=True)
def ssh_migrate_preflight(req):
    enforce_security(req, require_csrf=True)
    b = req.json()
    pw = None
    skey = None
    try:
        _check_fields(b, PREFLIGHT_FIELDS)
        pw = _req_str(b, "password", required=False, max_len=ssh_auto.PW_MAX_LEN)
        skey = _req_str(b, "ssh_key", required=False, max_len=ssh_auto.SSH_KEY_MAX_LEN)
        b.pop("password", None)
        b.pop("ssh_key", None)
        host = _req_str(b, "host", required=True, max_len=64)
        port = b.get("port", 22)
        res = ssh_auto.MANAGER.preflight(host=host, port=port, password=pw, ssh_key=skey, runner=_runner())
        return _no_store_json(res)
    except KaskadError as e:
        err = routes.core_error(e)
        err.message = ssh_auto.scrub_text(err.message, (pw, skey))
        raise err
    finally:
        if isinstance(b, dict):
            b.pop("password", None)
            b.pop("ssh_key", None)
        pw = None
        skey = None


@route("POST", r"/api/backup/ssh-migrate/start", auth="admin", csrf=True)
def ssh_migrate_start(req):
    enforce_security(req, require_csrf=True)
    b = req.json()
    pw = None
    skey = None
    try:
        _check_fields(b, START_FIELDS)
        pw = _req_str(b, "password", required=False, max_len=ssh_auto.PW_MAX_LEN)
        skey = _req_str(b, "ssh_key", required=False, max_len=ssh_auto.SSH_KEY_MAX_LEN)
        b.pop("password", None)
        b.pop("ssh_key", None)
        host = _req_str(b, "host", required=True, max_len=64)
        port = b.get("port", 22)
        inc_metrics = _opt_bool(b, "include_metrics", True)
        inc_ai = _opt_bool(b, "include_ai_memory", True)
        fin_imm = _opt_bool(b, "finalize_immediately", False)
        res = ssh_auto.MANAGER.start(
            host=host,
            port=port,
            password=pw,
            ssh_key=skey,
            include_metrics=inc_metrics,
            include_ai_memory=inc_ai,
            finalize_immediately=fin_imm,
            runner=_runner(),
        )
        _notify_changed()
        return _no_store_json(res)
    except KaskadError as e:
        err = routes.core_error(e)
        err.message = ssh_auto.scrub_text(err.message, (pw, skey))
        raise err
    finally:
        if isinstance(b, dict):
            b.pop("password", None)
            b.pop("ssh_key", None)
        pw = None
        skey = None


@route("GET", r"/api/backup/ssh-migrate/status", auth="admin", runs=True)
@route("GET", r"/api/migrate/dns-check", auth="admin", runs=True)
@route("POST", r"/api/migrate/dns-check", auth="admin", csrf=True)
@route("POST", r"/api/backup/ssh-migrate/dns-check", auth="admin", csrf=True)
def ssh_migrate_status(req):
    q = getattr(req, "query", None) or {}
    if req.method == "POST" or str(getattr(req, "path", "") or "").endswith("/dns-check") or str(q.get("dns_check") or "") == "1":
        return _ssh_migrate_dns_check(req)
    enforce_security(req, require_csrf=False)
    return _no_store_json(ssh_auto.MANAGER.status())


@route("GET", r"/api/backup/ssh-migrate/logs", auth="admin", runs=True)
def ssh_migrate_logs(req):
    enforce_security(req, require_csrf=False)
    q = getattr(req, "query", None) or {}
    return _no_store_json(ssh_auto.MANAGER.logs(since=q.get("since", 0), limit=q.get("limit", 200)))


@route("POST", r"/api/backup/ssh-migrate/cancel", auth="admin", csrf=True)
def ssh_migrate_cancel(req):
    enforce_security(req, require_csrf=True)
    b = req.json() if getattr(req, "body", b"") else {}
    _check_fields(b, CANCEL_FIELDS)
    wait_s = b.get("wait_s", 15.0)
    if isinstance(wait_s, bool) or not isinstance(wait_s, (int, float)) or not 0 <= float(wait_s) <= 30.0:
        raise HttpError(400, tr("backup.mig.err.bad_field", field="wait_s"))
    try:
        res = ssh_auto.MANAGER.cancel(wait_timeout=float(wait_s))
        _notify_changed()
        return _no_store_json(res)
    except KaskadError as e:
        raise routes.core_error(e)


@route("POST", r"/api/backup/ssh-migrate/finalize", auth="admin", csrf=True)
def ssh_migrate_finalize(req):
    enforce_security(req, require_csrf=True)
    b = req.json() if getattr(req, "body", b"") else {}
    _check_fields(b, FINALIZE_FIELDS)
    pw = skey = None
    try:
        pw = _req_str(b, "password", max_len=ssh_auto.PW_MAX_LEN)
        skey = _req_str(b, "ssh_key", max_len=ssh_auto.SSH_KEY_MAX_LEN)
        res = ssh_auto.MANAGER.finalize_cutover(password=pw, ssh_key=skey)
        _notify_changed()
        return _no_store_json(res)
    except KaskadError as e:
        err = routes.core_error(e)
        err.message = ssh_auto.scrub_text(err.message, (pw, skey))
        raise err
    finally:
        b.pop("password", None)
        b.pop("ssh_key", None)
        pw = skey = None


def _normalize_target_ip(raw_ip):
    if raw_ip is None:
        return "", None
    s = str(raw_ip).strip()
    if not s:
        return "", None
    if s.startswith("[") and "]" in s:
        s = s[1:s.index("]")]
    elif s.count(":") == 1:
        host_part, port_part = s.split(":", 1)
        if port_part.isdigit():
            s = host_part
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        raise HttpError(400, tr("backup.mig.err.bad_field", field="target_ip"))
    return str(addr), addr


def _resolve_live_records(ascii_domain):
    st_a, raw_a = site_dns.query(ascii_domain, site_dns.A)
    st_aaaa, raw_aaaa = site_dns.query(ascii_domain, site_dns.AAAA)
    if st_a == "fail" and st_aaaa == "fail":
        try:
            infos = socket.getaddrinfo(ascii_domain, None)
        except OSError:
            infos = []
        v4_seen = []
        v6_seen = []
        for info in infos:
            sockaddr = info[4] if len(info) > 4 else None
            if not sockaddr:
                continue
            try:
                ip_obj = ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0])
            except ValueError:
                continue
            ip_txt = str(ip_obj)
            if ip_obj.version == 4 and ip_txt not in v4_seen:
                v4_seen.append(ip_txt)
            elif ip_obj.version == 6 and ip_txt not in v6_seen:
                v6_seen.append(ip_txt)
        if v4_seen or v6_seen:
            st_a = "ok" if v4_seen else "none"
            st_aaaa = "ok" if v6_seen else "none"
            raw_a = v4_seen
            raw_aaaa = v6_seen

    a_list = []
    for item in raw_a or ():
        try:
            norm = str(ipaddress.ip_address(str(item)))
            if norm not in a_list:
                a_list.append(norm)
        except ValueError:
            continue
    aaaa_list = []
    for item in raw_aaaa or ():
        try:
            norm = str(ipaddress.ip_address(str(item)))
            if norm not in aaaa_list:
                aaaa_list.append(norm)
        except ValueError:
            continue
    return st_a, a_list, st_aaaa, aaaa_list


def _ssh_migrate_dns_check(req):
    is_post = req.method == "POST"
    enforce_security(req, require_csrf=is_post)
    if is_post:
        b = req.json() if getattr(req, "body", b"") else {}
        _check_fields(b, DNS_CHECK_FIELDS)
    else:
        q = getattr(req, "query", None) or {}
        b = {k: str(q[k]) for k in DNS_CHECK_FIELDS if k in q and q[k] is not None}

    raw_target = _req_str(b, "target_ip", required=False, max_len=64)
    if not raw_target:
        raw_target = _req_str(b, "new_ip", required=False, max_len=64)
    raw_dom = _req_str(b, "domain", required=False, max_len=253)

    st_snap = ssh_auto.MANAGER.status()
    job = st_snap.get("job") if isinstance(st_snap, dict) else None
    if not raw_target and isinstance(job, dict) and job.get("host"):
        raw_target = str(job.get("host"))
    norm_ip, target_addr = _normalize_target_ip(raw_target)

    if raw_dom:
        try:
            ascii_dom = site_model.parse_domain(raw_dom)
        except KaskadError as e:
            raise routes.core_error(e)
    else:
        st_doc = state.load() if state.exists() else {}
        cfg_dom = str(((st_doc.get("site") or {}).get("domain")) or st_snap.get("domain") or "").strip()
        ascii_dom = ""
        if cfg_dom:
            try:
                ascii_dom = site_model.parse_domain(cfg_dom)
            except KaskadError:
                ascii_dom = ""

    now_ts = int(time.time())
    if not ascii_dom:
        return _no_store_json({
            "ok": True,
            "domain": "",
            "target_ip": norm_ip,
            "a": [],
            "aaaa": [],
            "matched": False,
            "state": "no_domain",
            "cloudflare": False,
            "checked_at": now_ts,
        })

    disp_dom = site_model.unicode(ascii_dom)
    st_a, a_list, st_aaaa, aaaa_list = _resolve_live_records(ascii_dom)
    is_cf = bool(
        (a_list and all(any(ipaddress.ip_address(x) in net for net in site_dns.CF_NETS) for x in a_list))
        or (aaaa_list and all(any(ipaddress.ip_address(x) in net for net in site_dns.CF_NETS6) for x in aaaa_list))
    )

    is_v6 = bool(target_addr is not None and target_addr.version == 6)
    records = aaaa_list if is_v6 else a_list
    q_status = st_aaaa if is_v6 else st_a

    matched = False
    if not records:
        if q_status == "nxdomain":
            dns_state = "nxdomain"
        elif q_status == "fail":
            dns_state = "unknown"
        else:
            dns_state = "empty"
    elif norm_ip:
        if norm_ip in records and len(records) == 1:
            dns_state = "matched"
            matched = True
        elif norm_ip in records:
            dns_state = "partial"
        else:
            dns_state = "pending"
    else:
        dns_state = "resolved"

    return _no_store_json({
        "ok": True,
        "domain": disp_dom,
        "ascii_domain": ascii_dom,
        "target_ip": norm_ip,
        "record_type": "AAAA" if is_v6 else "A",
        "a": a_list,
        "aaaa": aaaa_list,
        "records": records,
        "matched": matched,
        "state": dns_state,
        "cloudflare": is_cf,
        "checked_at": now_ts,
    })


def dispatch(req):
    """Direct route dispatcher for ``/api/backup/ssh-migrate/*`` enforcing no-store headers on errors too."""
    r, m = routes.find(req.method, req.path)
    if r is None:
        resp = error_response(HttpError(404, "Not found"))
        resp.headers.update(NO_STORE_HEADERS)
        return resp
    if r == "method":
        resp = error_response(HttpError(405, "Method not allowed"))
        resp.headers.update(NO_STORE_HEADERS)
        return resp
    req.match = m
    try:
        resp = r.handler(req)
    except HttpError as e:
        resp = error_response(e)
    except KaskadError as e:
        resp = error_response(routes.core_error(e))
    resp.headers.update(NO_STORE_HEADERS)
    return resp
