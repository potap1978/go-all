"""``kaskadctl gw addresses …`` — the roles of the addresses by the command line (3.3.7.17 Ш5,
handoff/SPEC-R4-mip-2026-11-02.md §5.3; Р-16: everything new and «напрямую / для выхода / разнести / сбросить» — in
the CLI and MCP too, the exception of decision 13).

    gw addresses role <IP> give|reserve|off [--dry] [--yes] [--json]
                                                    «Приём» of one address: «принимать и выдавать», «только
                                                    принимать» (резерв), «не принимать» (``mip.set_role``)
    gw addresses give --mode one|mix|all | --v6 on|off|auto | --rotate N|off [--dry] [--yes] [--json]
                                                    the giving of the server (``mip.set_give``); ``--rotate`` —
                                                    «Менять адрес раз в N дней» of the subscription (Ш10)
    gw addresses give --drop-dark on|off [--dry] [--yes] [--json]
                                                    «Убирать замолчавшие» (Ш9, ``edge.set_drop``; alone)
    gw addresses back <IP> [--dry] [--yes] [--json] «Вернуть» an address the guard «замолчал» took out (``edge.back``)
    gw addresses pin <device|user|ugroup>:<id> n:<N>|host|inherit [--dry] [--yes] [--json]
    gw addresses v6 <device|user|ugroup>:<id> on|off|inherit [--dry] [--json]
                                                    the section ``addr`` of a level (``ops.cfg_set``): the pinned
                                                    address and «Строки IPv6»; inherit — «как выше»
    gw addresses name <IP> <имя>|off [--json]       Ш6 — only when ``gw/addrnames.py`` is in this tree
    gw addresses direct <IPv4>|main [--json]        «Напрямую — с адреса» (main — the address of the route again)
    gw addresses out <IPv4> on|off [--yes] [--json] «Для выхода: да / нет»
    gw addresses spread [--dry] [--yes] [--json]    «Разнести выходы по адресам»
    gw addresses reset [--yes] [--json]             «Сбросить выбор»

The core decides (``gw/mip.py``, ``gw/mip_spread.py``, ``gw/ops.py``) — the same functions as the panel, under the
lock of the state. A write with a dry run (role, give, pin, v6) takes its ``ver`` from the dry run of the same call
(as 3.3.7.16: nothing changed between what was looked at and what is written); ``--dry`` — «Что изменится» only. A
consequence to confirm (409 ``need: "confirm"`` of the core) — the list and «повторите с --yes: <команда>», the code
CONFLICT, nothing written (no question y/n); ``--json`` — the refusal with its ``data`` (``need``, ``consequences``,
``devices``). Codes: 0 — done, 2 — a wrong call, 3 — refused or ``--yes`` needed (as the other commands of the
addresses). The CLI passes no ``env`` to ``set_role``: the core reads ``SSH_CONNECTION`` itself (REV С-1). Names of
users and devices are data: printed as they are."""

import re
import shlex

from .. import errors, state
from ..cli import add_json_flag, emit
from ..i18n import has, tr

PIN = re.compile(r"n:[1-9][0-9]{0,3}|host|inherit")       # SPEC-R4 §4.1 придирка 1, §3.7: the tokens of ``pin``


def _r():
    from .cli import _r as runner
    return runner()


def _warnings(res):
    from .cli import _warnings as warn
    warn(res)


def _cmd(*words):
    """The command to repeat, as the person typed it, with ``--yes`` (the hint of a confirmation); a word with a space
    or a quote (``user:Мама Роза``) — in quotes of the shell, the copy runs as it is (REV-3317-Sh5 придирка 2)."""
    return " ".join(("kaskadctl", "gw", "addresses") + tuple(shlex.quote(str(w)) for w in words if w) + ("--yes",))


def confirmed(cmd, fn, *a, **kw):
    """``fn`` of the core; its 409 ``need: "confirm"`` (the words of the panel: «Сохранить всё равно?») said for the
    command line: the consequences and «повторите с --yes: <cmd>» (MCP — ``yes=true``, ``mcp/server.agent_words``).
    The data stay as the core gave them. Any other error — as it is."""
    try:
        return fn(*a, **kw)
    except errors.KaskadError as e:
        data = getattr(e, "data", None)
        if not isinstance(data, dict) or data.get("need") != "confirm":
            raise
        what = "; ".join(str(x) for x in data.get("consequences") or ()) or str(e)
        raise errors.ConflictError(tr("gw_mip.err.confirm", what=what, how=tr("gw_mip.confirm.cli", cmd=cmd)),
                                   data=data) from None


def _done(args, res):
    _warnings(res)
    emit(args, res, res["text"])
    return errors.OK


# ── «Что изменится» (CONTRACT-3317-give §8) and the block of the giving (§9) ───────────────────────────────

def num_text(x):
    """«адрес 2» / «адрес 3 (IPv6)» / «адрес для клиентов» of ``{n, fam}`` (``n`` null — the address for devices
    without a number, CONTRACT §8)."""
    x = x if isinstance(x, dict) else {}
    n = x.get("n")
    if not isinstance(n, int) or isinstance(n, bool):
        return tr("gw_cli.addr.num_host")
    return tr("gw_cli.addr.num6" if x.get("fam") == 6 else "gw_cli.addr.num", n=n)


def changes_lines(ch):
    """``changes.addr`` (whose address changes) and ``changes.reissue`` (who waits for new settings; ``hard`` — the
    old file does not connect) — at most 10 rows each, then «и ещё N»; a missing key is empty; nothing — «Ничего не
    изменится.»."""
    from . import registry
    from .cli_cfg import _rows, _who
    ch = ch if isinstance(ch, dict) else {}
    out = _rows("gw_cli.addr.chg_addr", ch.get("addr"), lambda x: tr(
        "gw_cli.addr.chg_addr_row", who=_who(x), before=num_text(x.get("before")), after=num_text(x.get("after"))),
        "gen")
    out += _rows("gw_cli.addr.chg_reissue", ch.get("reissue"), lambda x: tr(
        "gw_cli.addr.chg_reissue_hard" if x.get("hard") else "gw_cli.addr.chg_reissue_row", who=_who(x),
        kinds=", ".join(registry.titles([k for k in x.get("kinds") or () if isinstance(k, str)])) or "—"))
    return out or [tr("gw_cfgcli.chg.none")]


def dry_lines(res):
    """A dry run: «Что изменится (ничего не записано):», the changes, what the write would say (``warnings``: «через N
    дней переедут ≈ X», REV-3317-IP2-Sh10 Н1) and what it would ask."""
    out = [tr("gw_cli.addr.dry_head")] + ["  " + x for x in changes_lines(res.get("changes"))]
    out += ["  " + str(x) for x in res.get("warnings") or ()]
    ask = [str(x) for x in res.get("confirm") or ()]
    if ask:
        out.append(tr("gw_cli.addr.dry_confirm"))
        out += ["  " + x for x in ask]
    return out


def _why_text(code):
    key = "gw_give.why." + str(code)
    if not has(key) and has("gw_edge.why_give." + str(code)):
        key = "gw_edge.why_give." + str(code)                  # Ш9: «убран сторожем»
    return tr(key) if has(key) else str(code)


def give_lines(blk):
    """The text of ``give`` of ``gw addresses``: the mode, «Строки IPv6» and the given addresses by their numbers."""
    if not isinstance(blk, dict):
        return []
    mode, v6 = blk.get("mode"), blk.get("v6")
    out = [tr("gw_cli.addr.give_head", mode=tr("gw_cli.addr.mode_" + mode) if mode in ("one", "mix", "all")
              else str(mode), v6=tr("gw_cli.addr.v6_" + v6) if v6 in ("on", "off") else str(v6))]
    for it in blk.get("items") or ():
        if not isinstance(it, dict):
            continue
        line = tr("gw_cli.addr.give_item", num=num_text(it), ip=str(it.get("ip") or (blk.get("host") or {}).get(
            "host") or "—"), users=it.get("users") or 0, pinned=it.get("pinned") or 0, files=it.get("files") or 0)
        if not it.get("acts", True):
            line += " " + tr("gw_cli.addr.give_off", why=_why_text(it.get("why")))
        out.append("  " + line)
    for w in blk.get("warn") or ():
        key = "gw_give.warn." + str(w)
        out.append("  " + (tr(key) if has(key) else str(w)))
    return out + rotate_lines(blk)


def rotate_lines(blk):
    """«Смена адреса подписки» of the block (Ш10): every N days, the next boundary and who moves then — or why it
    moves nobody; after a boundary «Переход завершён» / «Переход идёт: забрали новое X из Y» (``sub_seen``)."""
    import time
    from ..i18n import trn
    r = blk.get("rotate") if isinstance(blk, dict) else None
    if not isinstance(r, dict) or not isinstance(r.get("every_d"), int):
        return []
    days = trn("gw_give.n.days", r["every_d"])
    if not r.get("acts"):
        key = "gw_give.rotate.why." + str(r.get("why"))
        return ["  " + tr("gw_give.cli.rotate_idle", days=days, why=tr(key) if has(key) else str(r.get("why")))]
    nxt = blk.get("next") if isinstance(blk.get("next"), dict) else {}
    at = r.get("next_at")
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if isinstance(at, int) else "—"
    out = ["  " + tr("gw_give.cli.rotate", days=days, at=when, who=trn("gw_give.n.users_move", nxt.get("move") or 0))]
    seen = blk.get("seen") if isinstance(blk.get("seen"), dict) else {}
    if r.get("done") is True:
        out.append("  " + tr("gw_give.cli.rotate_done"))
    elif r.get("done") is False:
        out.append("  " + tr("gw_give.cli.rotate_wait", fresh=seen.get("fresh") or 0, total=seen.get("total") or 0))
    return out


def has_names():
    """Ш6 (SPEC-R4 §4.8) is in this tree: ``gw/addrnames.py``. Not in 3.3.7.17 by default (§8.3): then there is no
    ``PUT /api/gw/addresses/name`` (404 as any unknown path), no ``gw addresses name`` and no MCP action (§8.1, REV
    З-7)."""
    import importlib.util
    return importlib.util.find_spec("kaskad.gw.addrnames") is not None


def give_doc(st, doc):
    """``give`` — the giving of the addresses (mode, «Строки IPv6», the elements with their numbers, users, pins and
    files) and ``nums`` — the register of the numbers: one shape for ``GET /api/gw/addresses`` and ``gw addresses
    --json`` (SPEC-R4 §5.2, §5.4; CONTRACT-3317-give §9). The name of an address (Ш6) is under ``host`` (masked by the
    stream mode), never ``name`` (REV З-6). -> ``({"give", "nums"}, warning | None)``: a block that cannot be built
    (an odd state: an old ``.kbk``, a hand edit) is ``give: null``, ``nums: null`` and a warning — the page, ``gw
    addresses --json`` and MCP ``gateway_addresses`` still answer, as with an unreadable pool: this reading is the way
    to look at the roles before a way back (REV-3317-Sh5 З-3). The words of the core are said; anything else — only
    that it failed (no text of an exception to the browser)."""
    from . import addresses, give
    try:
        m = addresses.load_cache()
        return {"give": give.block(st, m, doc), "nums": give.nums(st)}, None
    except errors.KaskadError as e:
        return {"give": None, "nums": None}, tr("gw_cli.addr.give_failed", err=str(e))
    except Exception as e:                              # noqa: BLE001 — a block of a page, never a broken page
        import sys
        sys.stderr.write("kaskad: give.block: %s\n" % type(e).__name__)   # the journal of the panel, one line
        return {"give": None, "nums": None}, tr("gw_cli.addr.give_failed_any")


# ── «Приём», выдача, уровни (3.3.7.17, CONTRACT-3317-give §5, §6) ────────────────────────────────────────

def _written(args, res, head):
    _warnings(res)
    emit(args, res, [head] + ["  " + x for x in changes_lines(res.get("changes"))])
    return errors.OK


def _dry_then_write(args, cmd, fn, *a, **kw):
    """The dry run of the core first: ``--dry`` — its «Что изменится», exit 0; else the write with its ``ver`` (409
    ``object_changed`` if something changed in between) and ``--yes``."""
    d = fn(*a, dry=True, **kw)
    if args.dry:
        emit(args, d, dry_lines(d))
        return None
    return confirmed(cmd, fn, *a, yes=bool(getattr(args, "yes", False)), want_ver=d.get("ver"), **kw)


def cmd_role(args):
    """``gw addresses role <IP> give|reserve|off`` — ``mip.set_role`` (CLI: no ``env`` — the core reads
    ``SSH_CONNECTION``; no ``local`` — no request of the panel)."""
    from . import mip
    res = _dry_then_write(args, _cmd("role", args.ip, args.role), mip.set_role, _r(), args.ip, args.role)
    return errors.OK if res is None else _written(args, res, res.get("text") or "")


def _rotate(word):
    """``--rotate N|off`` -> a whole number of days | "off" | None (no flag); else a usage error with the words of the
    core (1..90: ``mip.rotate_arg``)."""
    from . import mip
    if word is None or word == "off":
        return word
    days = int(word) if re.fullmatch(r"[0-9]{1,3}", word) else -1
    try:
        return mip.rotate_arg(days)
    except errors.KaskadError as e:
        raise errors.KaskadError(str(e), code=errors.USAGE)


def cmd_give(args):
    """``gw addresses give --mode one|mix|all | --v6 on|off|auto | --rotate N|off`` — ``mip.set_give`` (at least one of
    them); ``--drop-dark on|off`` (Ш9) — ``edge.set_drop``, alone."""
    from . import mip
    drop = getattr(args, "drop_dark", None)
    rot = _rotate(getattr(args, "rotate", None))
    if drop is not None:
        from . import edge
        if rot is not None:
            raise errors.KaskadError(tr("gw_give.cli.rotate_alone"), code=errors.USAGE)
        if args.mode is not None or args.v6 is not None:
            raise errors.KaskadError(tr("gw_edge.cli.drop_alone"), code=errors.USAGE)
        res = _dry_then_write(args, _cmd("give", "--drop-dark", drop), edge.set_drop, _r(), drop == "on")
        return errors.OK if res is None else _written(args, res, res.get("text") or "")
    if args.mode is None and args.v6 is None and rot is None:
        raise errors.KaskadError(tr("gw_cli.addr.give_none"), code=errors.USAGE)
    words = [w for k, v in (("--mode", args.mode), ("--v6", args.v6), ("--rotate", rot)) if v is not None
             for w in (k, str(v))]                                                           # one word each
    kw = {"rotate": rot} if rot is not None else {}
    res = _dry_then_write(args, _cmd("give", *words), mip.set_give, _r(), mode=args.mode, v6=args.v6, **kw)
    return errors.OK if res is None else _written(args, res, res.get("text") or "")


def _level(args):
    """(level, id, name) of ``<device|user|ugroup>:<id|name>`` (``cli_cfg.parse_target``; a bare id names its level by
    its prefix); not found — ``model.NotFound`` (code ERROR) with the words of ``cfg show``."""
    from .cli_cfg import find_target, parse_target
    level, ref = parse_target(args.target)
    obj = find_target(state.load(), level, ref)
    return level, obj["id"], str(obj.get("name") or obj["id"])


def _cfg_addr(args, field, tok, cmd):
    from . import ops
    level, oid, name = _level(args)
    value = {field: None if tok == "inherit" else tok}
    d = ops.cfg_set(_r(), level, oid, "addr", value=value, dry=True)
    if args.dry:
        emit(args, d, dry_lines(d))
        return errors.OK
    yes = {"yes": True} if getattr(args, "yes", False) else {}         # ``yes`` of ops.cfg_set — Ш2 (CONTRACT §0)
    res = confirmed(cmd, ops.cfg_set, _r(), level, oid, "addr", value=value, want_ver=d.get("ver"), **yes)
    if field == "v6":
        value_text = tr("gw_cli.addr.v6_" + tok) if tok in ("on", "off") else tok
    else:
        value_text = num_text({"n": int(tok[2:])}) if tok.startswith("n:") else tr("gw_cli.addr.num_host")
    head = tr("gw_cli.addr.%s_%s" % (field, "inherit" if tok == "inherit" else "set"), name=name, value=value_text)
    return _written(args, res, head)


def cmd_pin(args):
    """``gw addresses pin <level>:<id> n:<N>|host|inherit`` — ``cfg.addr.pin`` (IPv6 — only a device, with ``--yes``:
    a device without IPv6 does not connect, Р-8)."""
    if not PIN.fullmatch(args.value):
        raise errors.KaskadError(tr("gw_cli.addr.pin_bad", value=args.value[:40]), code=errors.USAGE)
    return _cfg_addr(args, "pin", args.value, _cmd("pin", args.target, args.value))


def cmd_v6(args):
    """``gw addresses v6 <level>:<id> on|off|inherit`` — ``cfg.addr.v6`` («Строки IPv6» of the level)."""
    return _cfg_addr(args, "v6", args.value, _cmd("v6", args.target, args.value))


def cmd_name(args):
    """``gw addresses name <IP> <имя>|off`` (Ш6) — ``addrnames.set_name``; registered only with the module."""
    from . import addrnames
    res = addrnames.set_name(_r(), args.ip, None if args.name == "off" else args.name)
    return _done(args, res)


# ── «Напрямую», «Для выхода», «Разнести», «Сбросить» (3.3.7.15 F12, functions of gw/mip.py) ───────────────

def cmd_direct(args):
    """``gw addresses direct <IPv4>|main`` — ``mip.set_direct`` (never asks; refusals with the way back)."""
    from . import mip
    ip = None if args.ip == "main" else args.ip
    return _done(args, mip.set_direct(_r(), ip=ip))


def cmd_out(args):
    """``gw addresses out <IPv4> on|off [--yes]`` — ``mip.set_out``; «off» on the address «напрямую» or the exits go
    from — the plan of the move, confirmed with ``--yes``."""
    from . import mip
    return _done(args, confirmed(_cmd("out", args.ip, args.on), mip.set_out, _r(), args.ip, args.on == "on",
                                 yes=bool(args.yes)))


def cmd_spread(args):
    """``gw addresses spread [--dry] [--yes]`` — ``mip_spread.spread_exits``: ``--dry`` — the plan only (``moves``,
    ``skipped``, ``consequences``), nothing written; without ``--yes`` a plan with moves — the refusal with the plan."""
    from . import mip_spread
    if args.dry:
        res = mip_spread.spread_exits(_r(), dry=True)
        lines = [res["text"]] + ["  " + x for x in res["consequences"]]
        _warnings(res)
        emit(args, res, lines)
        return errors.OK
    return _done(args, confirmed(_cmd("spread"), mip_spread.spread_exits, _r(), yes=bool(args.yes)))


def cmd_back(args):
    """``gw addresses back <IP> [--dry] [--yes]`` — «Вернуть» (``edge.back``): the address the guard «замолчал» took
    out is given again; the state is not written (Р-21)."""
    from . import edge
    res = _dry_then_write(args, _cmd("back", args.ip), edge.back, _r(), args.ip)
    return errors.OK if res is None else _written(args, res, res.get("text") or "")


def cmd_reset(args):
    """``gw addresses reset [--yes]`` — ``mip.reset_roles``: «напрямую», «для выхода», the giving and (3.3.7.17,
    CONTRACT §6) the pins of the levels go, «Приём» and the numbers stay; devices with files to issue again or a
    restart of xray (Reality on an IPv6) — confirmed with ``--yes``."""
    from . import mip
    return _done(args, confirmed(_cmd("reset"), mip.reset_roles, _r(), yes=bool(args.yes)))


# ── parser ─────────────────────────────────────────────────────────────────

def _yes(p):
    p.add_argument("--yes", action="store_true", help=tr("gw_cli.help.addresses_role_yes"))
    return p


def _dry(p):
    p.add_argument("--dry", action="store_true", help=tr("gw_cli.help.addresses_dry"))
    return p


def register(asub):
    """The commands of this module into the subparsers of ``gw addresses`` (``gw/cli.py``, next to ``exit``)."""
    p1 = _dry(_yes(add_json_flag(asub.add_parser("role", help=tr("gw_cli.help.addresses_role")))))
    p1.add_argument("ip", metavar="IP")
    p1.add_argument("role", choices=("give", "reserve", "off"), help=tr("gw_cli.help.addresses_role_arg"))
    p1.set_defaults(func=cmd_role)
    p1 = _dry(_yes(add_json_flag(asub.add_parser("give", help=tr("gw_cli.help.addresses_give")))))
    p1.add_argument("--mode", choices=("one", "mix", "all"), default=None, help=tr("gw_cli.help.addresses_mode"))
    p1.add_argument("--v6", choices=("on", "off", "auto"), default=None, help=tr("gw_cli.help.addresses_v6_server"))
    p1.add_argument("--drop-dark", dest="drop_dark", choices=("on", "off"), default=None,
                    help=tr("gw_edge.cli.help_drop"))
    p1.add_argument("--rotate", metavar="N|off", default=None, help=tr("gw_give.cli.help_rotate"))
    p1.set_defaults(func=cmd_give)
    p1 = _dry(_yes(add_json_flag(asub.add_parser("back", help=tr("gw_edge.cli.help_back")))))
    p1.add_argument("ip", metavar="IP")
    p1.set_defaults(func=cmd_back)
    p1 = _dry(_yes(add_json_flag(asub.add_parser("pin", help=tr("gw_cli.help.addresses_pin")))))
    p1.add_argument("target", metavar="LEVEL:ID", help=tr("gw_cli.help.addresses_level"))
    p1.add_argument("value", metavar="n:N|host|inherit")
    p1.set_defaults(func=cmd_pin)
    p1 = _dry(add_json_flag(asub.add_parser("v6", help=tr("gw_cli.help.addresses_v6"))))
    p1.add_argument("target", metavar="LEVEL:ID", help=tr("gw_cli.help.addresses_level"))
    p1.add_argument("value", choices=("on", "off", "inherit"))
    p1.set_defaults(func=cmd_v6)
    if has_names():
        p1 = add_json_flag(asub.add_parser("name", help=tr("gw_cli.help.addresses_name")))
        p1.add_argument("ip", metavar="IP")
        p1.add_argument("name", metavar="NAME|off")
        p1.set_defaults(func=cmd_name)
    p1 = add_json_flag(asub.add_parser("direct", help=tr("gw_cli.help.addresses_direct")))
    p1.add_argument("ip", metavar="IPv4|main", help=tr("gw_cli.help.addresses_direct_ip"))
    p1.set_defaults(func=cmd_direct)
    p1 = _yes(add_json_flag(asub.add_parser("out", help=tr("gw_cli.help.addresses_out"))))
    p1.add_argument("ip", metavar="IPv4")
    p1.add_argument("on", choices=("on", "off"), help=tr("gw_cli.help.addresses_out_on"))
    p1.set_defaults(func=cmd_out)
    p1 = _yes(add_json_flag(asub.add_parser("spread", help=tr("gw_cli.help.addresses_spread"))))
    p1.add_argument("--dry", action="store_true", help=tr("gw_cli.help.addresses_dry"))
    p1.set_defaults(func=cmd_spread)
    p1 = _yes(add_json_flag(asub.add_parser("reset", help=tr("gw_cli.help.addresses_reset"))))
    p1.set_defaults(func=cmd_reset)
