"""``kaskadctl gw v6 …`` — IPv6 for the devices by the command line (V6T, k3/handoff/SPEC-V6T-2026-11-02.md §9):

    gw v6 show [--json]           who has IPv6, why the others have not (``v6net.view`` — the same as GET /api/gw/v6)
    gw v6 off [--yes] [--json]    the emergency switch-off before a rollback of the version (§10.2): without ``--yes``
                                  — a refusal with the command to repeat (code 3), nothing changed

Switching on — only in the panel (CHECKLIST «Тексты»: what is new is turned on in the browser); the command says
where. The core decides (``v6net.switch``) under the lock of the state, as the panel. Names of exits and devices are
data: printed as they are. Codes: 0 — done, 1 — a step failed (everything as it was), 3 — ``--yes`` needed."""

from .. import errors, state
from ..cli import add_json_flag, emit
from ..i18n import tr, trn


def _r():
    from .cli import _r as runner
    return runner()


def _warnings(res):
    from .cli import _warnings as warn
    warn(res)


def _devices(n):
    return trn("gw_v6.n.devices", int(n or 0))


def show_lines(v):
    """The lines of ``gw v6 show`` of the view ``v`` (``v6net.view``)."""
    from . import registry, v6net
    out = [tr("gw_v6.cli.on", prefix=v["prefix"]) if v.get("on") else tr("gw_v6.cli.off")]
    if v.get("why"):
        out.append(tr("gw_v6.cli.why", why=v6net.reason(v["why"])))
    a = v.get("avail") or {}
    if not a.get("ok") and a.get("why"):
        out.append(tr("gw_v6.cli.avail", why=v6net.reason(a["why"])))
    if not v.get("on"):
        out.append(tr("gw_v6.cli.on_panel"))
    d = v.get("direct") or {}
    out.append(tr("gw_v6.cli.direct_yes", addr=d["addr6"]) if d.get("ok") else
               tr("gw_v6.cli.direct_no", why=v6net.reason(d.get("why") or "node_no_v6")))
    for e in v.get("exits") or []:
        if e.get("v6") is True:
            out.append(tr("gw_v6.cli.exit_yes", name=e["name"], addr=e.get("addr6") or "—"))
        else:
            code = "exit_no_v6" if e.get("v6") is False else "exit_unknown"
            out.append(v6net.reason(code, name=e["name"]))
    for kind, row in sorted((v.get("kinds") or {}).items()):
        title = registry.title(kind)
        if row.get("on"):
            out.append(tr("gw_v6.cli.kind_on", kind=title, net=", ".join(row.get("net6") or []) or "—"))
        else:
            out.append(tr("gw_v6.cli.kind_no", kind=title, why=v6net.reason(row.get("why") or "kind_off",
                                                                           mtu=row.get("mtu") or "—")))
    c = v.get("cap") or {}
    if c.get("why"):
        out.append(v6net.reason(c["why"]))
    elif c.get("oc") or c.get("ikev2"):
        out.append(tr("gw_v6.cli.cap"))
    if v.get("on"):
        dv = v.get("devices") or {}
        out.append(tr("gw_v6.cli.devices", open=_devices(dv.get("open")), closed=_devices(dv.get("closed"))))
        mtu = min([r["mtu"] for r in (v.get("kinds") or {}).values() if r.get("mtu")] or ["—"])
        for code, n in sorted((v.get("closed") or {}).items()):
            out.append(tr("gw_v6.cli.closed_row", why=v6net.reason(code, name="…", mtu=mtu), n=_devices(n)))
    if v.get("ovpn6"):
        out.append(tr("gw_v6.cli.ovpn", who=", ".join(x["name"] for x in v["ovpn6"])))
    return out


def cmd_show(args):
    from . import v6net
    v = v6net.view(state.load(), _r())
    emit(args, v, show_lines(v))
    return errors.OK


def cmd_off(args):
    """«Выключить» with ``--yes`` only (no question y/n, the owner's rule 07.10): IPv6 of the devices off entirely."""
    from . import v6net
    if not args.yes:
        raise errors.ConflictError(tr("gw_v6.cli.off_yes"), data={"need": "confirm"})
    res = v6net.switch(_r(), on_=False, yes=True)
    _warnings(res)
    emit(args, res, res["text"])
    return errors.OK


def register(sub):
    """``gw v6 show|off`` into the subparsers of ``gw`` (one line in gw/cli.py, стык С-V1)."""
    pv = sub.add_parser("v6", help=tr("gw_v6.help.v6"))
    vsub = pv.add_subparsers(dest="v6_cmd", metavar="show|off")
    vsub.required = True
    add_json_flag(vsub.add_parser("show", help=tr("gw_v6.help.show"))).set_defaults(func=cmd_show)
    p1 = add_json_flag(vsub.add_parser("off", help=tr("gw_v6.help.off")))
    p1.add_argument("--yes", action="store_true", help=tr("gw_v6.help.yes"))
    p1.set_defaults(func=cmd_off)
