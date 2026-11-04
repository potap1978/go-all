"""``kaskadctl gw tt …`` / ``gw tt-ok`` / ``gw tt-down`` — TrustTunnel without the panel (SPEC-TT §6.3, step В4).

    gw tt show [--json]              the card of the inbound, no secret — the shape of GET /api/gw/tt (``tt.show``)
    gw tt cert-sync [--quiet]        certbot's deploy hook 50-kaskad-tt: the renewed pair of the node's domain to the
                                     server (RENEWED_LINEAGE — only /etc/letsencrypt/live/<domain>); a pair refused
                                     while the copy serves on («kept») or an error — code 1: certbot says the hook failed
    gw tt watch [--quiet]            the minute timer kaskad-gw-tt-watch (Р-14): the certificate here, the shared 443
                                     (gw/sni443.py); always code 0, a trouble is said once (``tt.watch_round``)
    gw tt-ok                         code 0 — this version runs TrustTunnel (``ExecCondition=+`` of the units), else 5
    gw tt-down [--json]              before a rollback of the version: TrustTunnel off the machine, the records kept
                                     (``tt.tt_down``); switching it on in the panel brings it back

Links, passwords and files of the devices — only ``gw issue`` (the one command printing secrets). Switching the inbound
on, its port and settings — the shared commands (``gw inbound …``) and the panel; the shared 443 — ``site shared443``.
"""

import os
import sys

from .. import errors, paths, sysrun
from ..cli import add_json_flag, emit
from ..i18n import fmt_date, fmt_datetime, tr
from .inbounds import tt


def _r():
    return sysrun.default_runner()


def _yes_no(on):
    return tr("gw_tt_cli.word.yes") if on else tr("gw_tt_cli.word.no")


# ── show ───────────────────────────────────────────────────────────────────

def _cert_line(c):
    if c.get("mode") == "domain":
        until = tr("gw_tt_cli.show.until", date=fmt_date(c["until"]), days=c["days_left"]) \
            if c.get("until") and isinstance(c.get("days_left"), int) else ""
        return tr("gw_tt_cli.show.cert_domain", domain=c.get("domain") or "—", until=until)
    fp = c.get("fp") or ""
    return tr("gw_tt_cli.show.cert_self", fp=(fp[:16] + "…") if fp else "—")


def show_lines(res):
    """The card in lines of the language of the call (the SSH menu takes the JSON, kaskad-mcp — too)."""
    lines = []
    if res.get("down"):
        lines.append(tr("gw_tt_cli.show.down", at=fmt_datetime(res["down"].get("at"))))
    if not res.get("installed"):
        lines.append(tr("gw_tt_cli.show.not_installed"))
    else:
        if not res.get("enabled"):
            state = tr("gw_tt_cli.show.off")
        elif res.get("running"):
            state = tr("gw_tt_cli.show.running")
        elif res.get("idle"):                           # no account: the server waits, as designed (tt.has_accounts)
            state = tr("gw_tt_cli.show.idle")
        else:
            state = tr("gw_tt_cli.show.stopped")
        ports = ", ".join("%s/%s" % (p["port"], p["proto"]) for p in res.get("ports_view") or [])
        lines.append(tr("gw_tt_cli.show.head", state=state, ports=ports or "—", devices=res.get("devices", 0)))
        lines.append(tr("gw_tt_cli.show.server", ver=res.get("ver") or "—", h3=_yes_no(res.get("h3"))))
        lines.append(_cert_line(res.get("cert") or {}))
        udp = res.get("udp")
        if udp in ("shared", "closed"):
            lines.append(tr("gw_tt_cli.show.udp_shared" if udp == "shared" else "gw_tt_cli.show.udp_closed"))
    if res.get("shared443"):
        lines.append(tr("gw_tt_cli.show.shared443"))
    lines.extend("⚠ " + w for w in res.get("warnings") or [] if isinstance(w, str))
    return lines


def cmd_show(args):
    res = tt.show(_r())
    emit(args, res, show_lines(res))
    return errors.OK


# ── cert-sync (certbot's deploy hook) ──────────────────────────────────────

def _lineage():
    """RENEWED_LINEAGE of certbot — taken only in the shape certbot gives it: a directory right under
    /etc/letsencrypt/live (Kaskad never moves certbot's config dir). Another path is not a lineage of ours: None, and
    the call does nothing (``skipped`` "lineage")."""
    raw = os.environ.get("RENEWED_LINEAGE")
    if raw is None or raw == "":
        return None, False
    live = os.path.normpath(paths.P("/etc/letsencrypt/live"))
    p = os.path.normpath(raw)
    if os.path.dirname(p) != live or os.path.basename(p) in ("", ".", ".."):
        return None, True
    return p, False


SKIPPED = ("off", "self", "lineage", "no_adapter")


def cert_text(res):
    """One line of ``cert-sync`` for a person (the hook's output goes to certbot's log)."""
    action = res.get("action")
    if not res.get("ok"):
        return tr("gw_tt_cli.cert.kept" if action == "kept" else "gw_tt_cli.cert.error", error=res.get("error") or "?")
    if action in ("reloaded", "copied", "same"):
        return tr("gw_tt_cli.cert." + action)
    why = res.get("skipped") if res.get("skipped") in SKIPPED else "off"
    return tr("gw_tt_cli.cert.skip_" + why)


def cmd_cert_sync(args):
    lineage, foreign = _lineage()
    if foreign:
        res = {"ok": True, "action": "none", "skipped": "lineage"}
    else:
        from .. import state
        ad = tt.registry.get(tt.KIND)
        res = ad.cert_sync(_r(), state.load(), lineage=lineage) if ad is not None else \
            {"ok": True, "action": "none", "skipped": "no_adapter"}
    if args.json:
        emit(args, res)
    elif not res.get("ok"):
        sys.stderr.write(cert_text(res) + "\n")       # П-3: certbot says the hook failed, the copy serves on
    elif not args.quiet or res.get("action") in ("reloaded", "copied"):
        emit(args, res, cert_text(res))
    return errors.OK if res.get("ok") else errors.ERROR


# ── watch (the minute timer) ───────────────────────────────────────────────

def cmd_watch(args):
    from .. import state
    res = tt.watch_round(_r(), state.load())
    if args.json:
        emit(args, res)
    elif args.quiet:
        emit(args, res, res["say"])
    else:
        c = res.get("cert") or {}
        lines = [tr("gw_tt_cli.watch.cert", action=c.get("action") or "none",
                    skipped=(" (%s)" % c["skipped"]) if c.get("skipped") else "")]
        if c.get("error"):
            lines.append(c["error"])
        if res.get("sni443") is not None:
            s = res["sni443"]
            lines.append(tr("gw_tt_cli.watch.sni443", action=(s.get("action") if isinstance(s, dict) else None) or "none"))
        emit(args, res, lines)
    return errors.OK                                    # REV-3317-TT-V2 №2: a timer failing every minute is noise


# ── tt-ok, tt-down ─────────────────────────────────────────────────────────

def cmd_ok(args):
    ok = tt.known()
    if args.json:
        emit(args, {"ok": ok, "kind": tt.KIND})
    return errors.OK if ok else errors.UNSUPPORTED     # 1…254: systemd skips the unit (never 255 — a failure)


def cmd_down(args):
    res = tt.tt_down(_r())
    lines = [tr("gw_tt_cli.down.done", steps=", ".join(res["done"]) or "—")]
    if res.get("banned"):
        lines.append(tr("gw_tt_cli.down.banned"))
    lines.extend("⚠ " + w for w in res.get("warnings") or [])
    # REV-3317-TT-V4a С-1: not everything down (a step, gw apply) — no «roll back now»: the old version would come up
    # over a TrustTunnel half there (the shared 443, a sidecar)
    lines.append(tr("gw_tt_cli.down.next" if res.get("ok") else "gw_tt_cli.down.partial"))
    emit(args, res, lines)
    return errors.OK if res.get("ok") else errors.ERROR


def register(sub):
    """``gw tt``, ``gw tt-ok`` and ``gw tt-down`` into the parser of ``gw`` (``sub``: its subparsers)."""
    pt = sub.add_parser("tt", help=tr("gw_tt_cli.help.tt"))
    tsub = pt.add_subparsers(dest="tt_cmd", metavar=tr("cli.metavar_command"))
    tsub.required = True
    add_json_flag(tsub.add_parser("show", help=tr("gw_tt_cli.help.show"))).set_defaults(func=cmd_show)
    p1 = add_json_flag(tsub.add_parser("cert-sync", help=tr("gw_tt_cli.help.cert_sync")))
    p1.add_argument("--quiet", action="store_true", help=tr("gw_tt_cli.help.quiet"))
    p1.set_defaults(func=cmd_cert_sync)
    p1 = add_json_flag(tsub.add_parser("watch", help=tr("gw_tt_cli.help.watch")))
    p1.add_argument("--quiet", action="store_true", help=tr("gw_tt_cli.help.quiet"))
    p1.set_defaults(func=cmd_watch)
    add_json_flag(sub.add_parser("tt-ok", help=tr("gw_tt_cli.help.ok"))).set_defaults(func=cmd_ok)
    add_json_flag(sub.add_parser("tt-down", help=tr("gw_tt_cli.help.down"))).set_defaults(func=cmd_down)
