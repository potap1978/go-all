"""Panel API for in-place port forward editing, comment updates, and IPv6 targets (q05/q06).

Registers ``PUT /api/forwards/<proto>/<port>`` via ``@route`` (admin auth + CSRF + Origin checks enforced
by ``panel/server.py``). Coordinator imports this module in ``panel/server.py`` at merge.
"""

import re

from .. import forwards, util
from ..errors import KaskadError
from ..i18n import tr
from . import routes
from .routes import HttpError, json_response, route

ALLOWED_FIELDS = ("to", "to_port", "name", "family", "force", "allow_duplicate", "expected")
_PORT_RE = re.compile(r"\A[0-9]{1,5}\Z")


def _warnings(res):
    out = []
    for src in (res, (res or {}).get("apply") if isinstance(res, dict) else None):
        if isinstance(src, dict):
            out.extend(util.redact(w) for w in src.get("warnings") or [] if isinstance(w, str))
    return out


def _opt_str(body, key, max_len=64, allow_empty=False):
    if key not in body or body[key] is None:
        return None
    v = body[key]
    if isinstance(v, bool) or not isinstance(v, str):
        raise HttpError(400, tr("panel.api.fieldString", field=key))
    if not allow_empty and not v.strip():
        raise HttpError(400, tr("panel.api.fieldMissing", field=key))
    if len(v) > max_len:
        raise HttpError(400, tr("panel.api.fieldTooLong", field=key, max=max_len))
    return v


def _opt_port(body, key):
    if key not in body or body[key] is None:
        return None
    v = body[key]
    if isinstance(v, bool) or not isinstance(v, (int, str)) or (isinstance(v, str) and not _PORT_RE.match(v)):
        raise HttpError(400, tr("panel.api.badPort", field=key))
    n = int(v)
    if not 1 <= n <= 65535:
        raise HttpError(400, tr("panel.api.badPort", field=key))
    return n


def _opt_family(body):
    if "family" not in body or body["family"] is None:
        return None
    v = body["family"]
    if isinstance(v, bool):
        raise HttpError(400, tr("forwards.bad_family"))
    if isinstance(v, int) and v in (4, 6):
        return v
    if isinstance(v, str) and v.strip() in ("4", "6"):
        return int(v.strip())
    raise HttpError(400, tr("forwards.bad_family"))


def _opt_bool(body, key, default=False):
    if key not in body or body[key] is None:
        return default
    v = body[key]
    if not isinstance(v, bool):
        raise HttpError(400, tr("panel.api.fieldBool", field=key))
    return v


@route("PUT", r"/api/forwards/(?P<proto>tcp|udp)/(?P<port>[0-9]{1,5})")
def forwards_edit(req):
    """Edit a forward, optionally checking the original target and name."""
    from . import api

    b = req.json()
    for k in b:
        if k not in ALLOWED_FIELDS:
            raise HttpError(400, tr("forwards.bad_field", field=str(k)[:40]))
    to = _opt_str(b, "to", max_len=64, allow_empty=False)
    to_port = _opt_port(b, "to_port")
    name = _opt_str(b, "name", max_len=64, allow_empty=True)
    family = _opt_family(b)
    force = _opt_bool(b, "force", False)
    allow_duplicate = _opt_bool(b, "allow_duplicate", False)
    expected = None
    if "expected" in b:
        e = b["expected"]
        if not isinstance(e, dict) or set(e) != {"to", "to_port", "name"} or None in e.values():
            raise HttpError(400, tr("forwards.bad_field", field="expected"))
        expected = (_opt_str(e, "to", max_len=64, allow_empty=False), _opt_port(e, "to_port"),
                    _opt_str(e, "name", max_len=64, allow_empty=True))
    try:
        res = forwards.edit(
            api.runner(),
            req.match.group("proto"),
            req.match.group("port"),
            to=to,
            to_port=to_port,
            name=name,
            family=family,
            force=force,
            allow_duplicate=allow_duplicate,
            expected=expected,
        )
    except KaskadError as e:
        if (getattr(e, "data", None) or {}).get("gone"):
            raise HttpError(404, util.redact(str(e)), code="gone", data={"gone": True})
        raise routes.core_error(e)
    finally:
        api._changed()
    return json_response({
        "ok": True,
        "forward": res["forward"],
        "previous": res["previous"],
        "changed": res["changed"],
        "warnings": _warnings(res),
    })
