"""The panel of «IPv6 для устройств» (V6T, k3/handoff/SPEC-V6T-2026-11-02.md §9; one line in panel/__init__.py
``MODULES``, стык С-V4):

    GET /api/gw/v6    {on, want, why?, prefix, off, sticky, avail {ok, why?}, direct {ok, addr6?, why?}, kinds {kind:
                      {on, net6, why?, mtu?}}, exits [{id, name, v6, addr6?, loc?, at?, err?}], closed {code: n},
                      devices {open, closed}, cap {oc, ikev2, why?}, ovpn6 [{id, name}], ver}   (``v6net.view``)
    PUT /api/gw/v6    {on?, prefix?: "keep"|"new"|"fd…/48", off?: [kind], ver, yes?}; ``?dry=1`` or ``"dry": true`` —
                      «Что изменится» {dry, ver, changes, confirm}, nothing written, ``ver`` not needed

A write: ``ver`` required (400 ``ver_required``; another — 409 ``object_changed``); a field not of the list — 400
``field``; a restart (OpenVPN at the first switch-on) without ``yes`` — 409 ``need: "confirm"`` with ``consequences``;
what stands in the way of the switch-on — 409 with its reason (``data.reason``: the code of ``v6net.REASONS``,
``busy``, ``port``, ``nft``, ``gw_off``, ``prefix_taken``); a prefix that is not a /48 of fd00::/8 — 400
``prefix_bad``; a step that failed — 409 ``v6_step`` (``data.step``, ``data.undo``; ``data.on`` — IPv6 was on and
works as before, with its prefix: a change refused; otherwise IPv6 off, everything as before).
Admin and CSRF as every PUT of the gateway (``routes.route``). A restart of xray the write owes (none expected: the
twins come hot) waits for the answer (``api._xray_after``)."""

from ..errors import KaskadError
from ..panel import api
from ..panel.routes import route
from . import policy_ops as pops

FIELDS = ("on", "prefix", "off", "ver", "yes", "dry")


@route("GET", r"/api/gw/v6")
def gw_v6_get(req):
    from . import v6net
    return api.ok(**v6net.view(api._st(), api.runner()))


@route("PUT", r"/api/gw/v6")
def gw_v6_put(req):
    from . import v6net
    b = req.json()
    if not isinstance(b, dict):
        api._refused(pops.bad_field("body"))
    api._only(b, FIELDS)
    on_ = api._bool(b, "on")
    pfx = b.get("prefix")
    if pfx is not None and not (isinstance(pfx, str) and 0 < len(pfx) <= 64):
        api._refused(pops.bad_field("prefix"))
    off = b.get("off")
    if off is not None:
        try:
            off = v6net.off_list(off)
        except KaskadError as e:
            api._refused(e)
    yes = bool(api._bool(b, "yes", False))
    dry = api._dry(req) or api._bool(b, "dry", False) is True
    want = api._need_ver(req, b, dry=dry)
    kw = dict(on_=on_, prefix=pfx, off=off, want_ver=want, yes=yes, panel=True)
    if dry:
        return api.ok(**api._pcall(v6net.switch, api.runner(), dry=True, **kw))
    res = api._xray_after(req, v6net.switch, api.runner(), **kw)
    return api.ok(**res)
